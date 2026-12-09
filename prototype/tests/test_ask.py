"""NL->SQL flow with a fake Claude client (no network, no API key)."""
from types import SimpleNamespace

import pytest

from cagr.ask import AskError, SqlPlan, ask, run_sql, validate_sql


class FakeMessages:
    def __init__(self, plans: list[SqlPlan]):
        self.plans = list(plans)
        self.parse_calls: list[dict] = []
        self.create_calls: list[dict] = []

    def parse(self, **kw):
        self.parse_calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=self.plans.pop(0))

    def create(self, **kw):
        self.create_calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="AAA led with 10.0%.")])


class FakeClient:
    def __init__(self, plans):
        self.beta = SimpleNamespace(messages=FakeMessages(plans))


BEST_BANK = SqlPlan(
    sql="SELECT ticker, name, tsr_cagr_5y FROM group_metrics WHERE group_name = 'Banks' "
        "ORDER BY tsr_cagr_5y DESC NULLS LAST LIMIT 1",
    chart_type="bar", x="ticker", y="tsr_cagr_5y", color=None, title="Best bank")


def test_ask_end_to_end(seeded):
    client = FakeClient([BEST_BANK])
    res = ask("which bank had the best 5-year TSR?", seeded, client=client)
    assert res.frame()["ticker"].tolist() == ["AAA"]
    assert res.answer.startswith("AAA")
    call = client.beta.messages.parse_calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["fallbacks"] == "default"
    assert "group_metrics" in call["system"] and "Banks: AAA, BBB" in call["system"]


def test_ask_retries_once_on_bad_sql(seeded):
    bad = BEST_BANK.model_copy(update={"sql": "SELECT nope FROM group_metrics"})
    client = FakeClient([bad, BEST_BANK])
    res = ask("best bank?", seeded, client=client)
    assert res.frame()["ticker"].tolist() == ["AAA"]
    retry_msgs = client.beta.messages.parse_calls[1]["messages"]
    assert "failed" in retry_msgs[-1]["content"]


def test_refusal_is_reported(seeded):
    client = FakeClient([BEST_BANK])
    client.beta.messages.parse = lambda **kw: SimpleNamespace(stop_reason="refusal", parsed_output=None)
    with pytest.raises(AskError, match="declined"):
        ask("x", seeded, client=client)


@pytest.mark.parametrize("sql", [
    "DROP TABLE prices",
    "DELETE FROM prices",
    "SELECT 1; DROP TABLE prices",
    "COPY prices TO '/tmp/x.csv'",
    "ATTACH '/tmp/other.db'",
    "INSTALL httpfs",
])
def test_validate_sql_rejects_non_select(sql):
    with pytest.raises(AskError):
        validate_sql(sql)


def test_run_sql_blocks_file_access_and_writes(seeded):
    import duckdb

    with pytest.raises(duckdb.Error):
        run_sql(seeded.db_file, "SELECT * FROM read_csv('/etc/hosts')", 10)
    assert run_sql(seeded.db_file, "SELECT count(*) AS n FROM prices;", 10)["n"].iloc[0] > 0
