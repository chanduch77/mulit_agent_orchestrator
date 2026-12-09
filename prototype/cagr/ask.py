"""'Ask the data': plain-English question -> Claude writes DuckDB SQL -> run read-only -> answer + chart.

Flow (code-controlled, not an agent):
  1. Claude gets the live schema + domain notes and returns a structured SqlPlan (SQL + chart spec).
  2. The SQL is checked (exactly one SELECT) and run on a read-only connection with file and
     network access disabled. On a SQL error Claude gets one retry with the error message.
  3. Claude phrases a short answer from the result rows.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

import duckdb
import pandas as pd
from pydantic import BaseModel, Field

from cagr import db
from cagr.config import AppConfig

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AskError(RuntimeError):
    """The question could not be answered (refusal, invalid SQL after retry, ...)."""


class SqlPlan(BaseModel):
    """What Claude returns for a question."""

    sql: str = Field(description="One DuckDB SELECT (or WITH ... SELECT) statement answering the question.")
    chart_type: Literal["bar", "scatter", "line", "table"] = Field(
        description="bar for rankings/comparisons, scatter for two metrics, line for time series, table otherwise.")
    x: str | None = Field(description="Result column for the x axis, or null for table.")
    y: str | None = Field(description="Result column for the y axis, or null for table.")
    color: str | None = Field(description="Optional result column to split series by, else null.")
    title: str = Field(description="Short chart title.")


class AskResult(BaseModel):
    question: str
    plan: SqlPlan
    answer: str
    rows: list[dict[str, Any]]
    columns: list[str]

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=self.columns)


# ------------------------------------------------------------------ SQL safety
def validate_sql(sql: str) -> str:
    """Return the single statement if it is a read-only SELECT, else raise AskError."""
    sql = sql.strip().rstrip(";").strip()
    try:
        stmts = duckdb.extract_statements(sql)
    except duckdb.Error as e:
        raise AskError(f"SQL does not parse: {e}") from e
    if len(stmts) != 1:
        raise AskError("Exactly one SQL statement is allowed.")
    if stmts[0].type != duckdb.StatementType.SELECT:
        raise AskError(f"Only SELECT queries are allowed (got {stmts[0].type.name}).")
    return sql


def run_sql(path: Path, sql: str, max_rows: int) -> pd.DataFrame:
    """Execute validated SQL on a locked-down read-only connection."""
    sql = validate_sql(sql)
    con = db.safe_query_connection(path)
    try:
        return con.sql(sql).limit(max_rows).df()
    finally:
        con.close()


# ------------------------------------------------------------------ prompt context
def schema_description(path: Path) -> str:
    """Columns of every table/view, plus the groups and tickers actually in the database."""
    with db.session(path, read_only=True) as con:
        cols = con.execute("""
            SELECT table_name, string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
            FROM information_schema.columns WHERE table_schema = 'main'
            GROUP BY table_name ORDER BY table_name""").fetchall()
        groups = con.execute("""
            SELECT group_name, string_agg(ticker, ', ' ORDER BY ticker) FROM company_groups
            GROUP BY group_name ORDER BY group_name""").fetchall()
        companies = con.execute("SELECT ticker, name FROM companies ORDER BY ticker").fetchall()
    lines = ["Tables and views:"] + [f"- {t}({c})" for t, c in cols]
    lines += ["", "Groups (company_groups.group_name):"] + [f"- {g}: {t}" for g, t in groups]
    lines += ["", "Companies:"] + [f"- {t}: {n}" for t, n in companies]
    return "\n".join(lines)


SYSTEM_TEMPLATE = """You translate questions about company growth and shareholder returns into DuckDB SQL.

{schema}

Semantics:
- All *_cagr values are decimal fractions (0.153 = 15.3% a year). CAGR = compound annual growth rate.
- tsr_cagr = total shareholder return CAGR from dividend- and split-adjusted prices (dividends reinvested).
- revenue_cagr, net_income_cagr, eps_cagr come from annual reports (SEC 10-K for US companies;
  Yahoo statements for others, which only cover ~4 years so 5y/10y are often NULL).
- excess_tsr_<n>y = company TSR CAGR minus the benchmark's ({benchmark}) TSR CAGR over the same horizon.
- Benchmarks ({benchmarks}) are rows in metrics/metrics_wide/prices but are NOT in company_groups.
- group_metrics is the easiest starting point: one row per (group, company) with every horizon as columns.
- The metrics table is long-format: (ticker, metric, years, value); metric in
  tsr_cagr | revenue_cagr | net_income_cagr | eps_cagr; years in {years}.
- prices has one row per trading day (adj_close); fundamentals has one row per fiscal year,
  metric in revenue | net_income | eps_diluted, in the company's reporting currency.
- Revenue/income for non-US companies is in local currency; compare growth rates, not levels, across currencies.
- When the user says "5-year" use the _5y columns; with no horizon given, use 5 years.
- Match group names from the list above even if the user abbreviates them ("banks" -> 'US Banks').

Rules:
- Return exactly one read-only SELECT statement (CTEs allowed). No DDL/DML, no PRAGMA, no file functions.
- Always include ticker (and name when available) for company-level results; ORDER BY the ranked metric
  and use NULLS LAST; LIMIT to what the question needs.
- Keep CAGR columns as fractions (the app formats them). Use clear column aliases.
- For price history questions, aggregate to monthly (date_trunc('month', date)) unless days are needed.
"""


def build_system(cfg: AppConfig) -> str:
    s = cfg.settings
    return SYSTEM_TEMPLATE.format(
        schema=schema_description(cfg.db_file), benchmark=s.default_benchmark,
        benchmarks=", ".join(s.benchmarks), years=", ".join(map(str, s.cagr_years)),
    )


# ------------------------------------------------------------------ Claude calls
def _check_stop(msg: Any) -> None:
    if getattr(msg, "stop_reason", None) == "refusal":
        raise AskError("The model declined this question.")
    if getattr(msg, "stop_reason", None) == "max_tokens":
        raise AskError("The model ran out of output tokens; try a narrower question.")


def plan_sql(client: Any, cfg: AppConfig, system: str, messages: list[dict[str, Any]]) -> SqlPlan:
    llm = cfg.settings.llm
    msg = client.beta.messages.parse(
        model=llm.model,
        max_tokens=16000,
        betas=[FALLBACK_BETA],
        fallbacks="default",  # re-run on a fallback model if the primary declines
        output_config={"effort": llm.effort},
        system=system,
        messages=messages,
        output_format=SqlPlan,
    )
    _check_stop(msg)
    if msg.parsed_output is None:
        raise AskError("The model did not return a query plan.")
    return msg.parsed_output


def summarise(client: Any, cfg: AppConfig, question: str, plan: SqlPlan, df: pd.DataFrame) -> str:
    """Short plain-English answer grounded in the result rows."""
    preview = df.head(50).to_csv(index=False, float_format="%.4f")
    msg = client.beta.messages.create(
        model=cfg.settings.llm.model,
        max_tokens=2000,
        betas=[FALLBACK_BETA],
        fallbacks="default",
        output_config={"effort": "low"},
        system=("Answer the user's question in 1-3 sentences using only the query result given. "
                "Columns ending in _cagr or starting with excess_ are fractions: write them as percentages "
                "with one decimal. If the result is empty or cannot answer the question, say so plainly."),
        messages=[{"role": "user", "content":
                   f"Question: {question}\n\nSQL:\n{plan.sql}\n\nResult ({len(df)} rows, first 50 shown):\n{preview}"}],
    )
    _check_stop(msg)
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def ask(question: str, cfg: AppConfig, client: Any | None = None) -> AskResult:
    """Answer a natural-language question over the DuckDB tables."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    system = build_system(cfg)
    messages: list[dict[str, Any]] = [{"role": "user", "content": question}]
    plan = plan_sql(client, cfg, system, messages)
    try:
        df = run_sql(cfg.db_file, plan.sql, cfg.settings.llm.max_rows)
    except (AskError, duckdb.Error) as e:
        log.info("retrying after SQL error: %s", e)
        messages += [
            {"role": "assistant", "content": plan.model_dump_json()},
            {"role": "user", "content": f"That SQL failed: {e}\nFix it and return a corrected plan."},
        ]
        plan = plan_sql(client, cfg, system, messages)
        try:
            df = run_sql(cfg.db_file, plan.sql, cfg.settings.llm.max_rows)
        except duckdb.Error as e2:
            raise AskError(f"Query failed twice: {e2}") from e2
    answer = summarise(client, cfg, question, plan, df)
    df = df.astype(object).where(df.notna(), None)
    return AskResult(question=question, plan=plan, answer=answer,
                     rows=df.to_dict(orient="records"), columns=list(df.columns))
