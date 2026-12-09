# Company growth & shareholder-return dashboards

Compare **revenue / net income / EPS growth** with **total shareholder return (TSR)** across
groups of companies, over 3, 5 and 10 years, against the S&P 500. Data comes from free
sources and is cached in a local DuckDB database. An **Ask the data** tab lets you type a
question in plain English; Claude turns it into SQL over the database.

| Source | Used for | Key |
|---|---|---|
| SEC EDGAR (`data.sec.gov`) | US annual revenue, net income, diluted EPS (10-K) | none (contact email in User-Agent) |
| Yahoo Finance (`yfinance`) | dividend-adjusted prices → TSR, benchmarks, non-US statements | none |
| FRED | optional `FRED:SP500` benchmark | `FRED_API_KEY` |
| Financial Modeling Prep | optional helper `market_data_apis.fmp()` | `FMP_API_KEY` |
| Anthropic API | Ask the data tab | `ANTHROPIC_API_KEY` |

## Quick start

```bash
cd prototype
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env        # then edit: SEC_USER_AGENT="Your Name you@example.com", ANTHROPIC_API_KEY=...

python -m cagr refresh      # download everything once (~30 s), compute metrics
streamlit run app.py        # open http://localhost:8501
```

The original one-off script still works on its own:

```bash
python market_data_apis.py AAPL MSFT NVDA GOOGL AMZN META --years 5   # writes cagr_summary.csv
```

## Defining company groups

Edit [config/groups.yaml](config/groups.yaml):

```yaml
groups:
  US Big Tech: [AAPL, MSFT, NVDA, GOOGL, AMZN, META]      # plain list
  Indian IT:
    description: Indian IT services majors (NSE, INR)
    tickers: [TCS.NS, INFY.NS, WIPRO.NS, HCLTECH.NS]
```

Use Yahoo symbols (`.NS` NSE, `.L` London, `.T` Tokyo…). A ticker may appear in several groups.
Then click **Refresh data** in the app sidebar or run `python -m cagr refresh`.

Settings in the same file: CAGR horizons, benchmarks (`^SP500TR` total-return index by default,
`^GSPC` price index; add `^NSEI` for a Nifty-50 comparison), cache lifetimes and the LLM model.

## The dashboards

1. **Group overview** – TSR CAGR vs revenue CAGR scatter (with the benchmark's TSR and a
   "TSR = revenue growth" diagonal), headline stats and a ranked table for the chosen horizon.
2. **Company drill-down** – dividend-adjusted price (log scale), revenue, split-adjusted EPS and
   net income, each with the dashed constant-growth CAGR path for the selected window.
3. **Benchmark** – growth of 100 for each company vs the benchmark, and a diverging bar chart of
   TSR CAGR minus the benchmark's.
4. **Ask the data** – e.g. *"which bank had the best 5-year TSR?"*. Shows the answer, a chart,
   the result table and the SQL.

## CLI

```bash
python -m cagr refresh                     # all groups; only re-downloads stale data
python -m cagr refresh --group "US Banks"  # one group (repeatable)
python -m cagr refresh --force             # ignore the cache
python -m cagr show --group "US Banks" --years 3
```

## How the cache works

`data/market.duckdb` (git-ignored) holds:

| Table / view | Contents |
|---|---|
| `prices` | daily dividend/split-adjusted close per ticker |
| `fundamentals` | annual revenue, net_income, eps_diluted per ticker (+ source: sec/yahoo) |
| `fetch_log` | last successful download per ticker & source → TTL check |
| `companies`, `company_groups` | names, currency, group membership (mirrors the YAML) |
| `metrics` | long format: ticker, metric, years (3/5/10), value, window dates |
| `metrics_wide` (view) | one row per ticker: `tsr_cagr_5y`, `revenue_cagr_10y`, … |
| `group_metrics` (view) | `metrics_wide` + group + `excess_tsr_<n>y` vs the default benchmark |

Prices are re-downloaded at most every 24 h and fundamentals every 7 days (configurable).
Metrics are always recomputed from the cache, without network calls. You can query the file
directly: `duckdb data/market.duckdb "select * from group_metrics"`.

DuckDB allows one writing process at a time: if a CLI refresh runs while the app is open,
the app may briefly report the database is locked. Refresh again after it finishes.

## Ask the data – how it works and its safeguards

1. The live schema, group names and metric definitions are sent to Claude (`claude-opus-5-5`,
   set in `groups.yaml`), which returns a structured plan: one SQL query plus a chart spec.
2. The SQL must parse as **exactly one SELECT**. It runs on a **read-only** DuckDB connection with
   **file and network access disabled**, so it can't modify data or read other files. Results
   are capped at 1,000 rows.
3. If the SQL errors, Claude gets one retry with the error message. A second call then
   writes a 1–3 sentence answer from the result rows.

Only the schema, your question and up to 50 result rows are sent to the API. Server-side
refusal fallback (`fallbacks: "default"`) is enabled, so if the primary model declines a
request, the API retries it on a fallback model. Each question costs two API calls.

## Methodology notes and limits

- **CAGR** = (end / start)^(1/years) − 1. The start point is the observation nearest to
  *end − N years* (±31 days), so 52/53-week fiscal years still line up. CAGR is undefined (blank)
  when the start or end value is ≤ 0, e.g. a loss year.
- **TSR** uses Yahoo `auto_adjust=True` closes: dividends reinvested, splits adjusted.
- **SEC tags**: revenue merges several XBRL tags (companies switch tags over time; banks report
  `RevenuesNetOfInterestExpense`). The most recently filed value wins, so restatements apply.
- **EPS** from old 10-Ks is restated to today's share count using Yahoo split history
  (NVDA's 2021 and 2024 splits).
- **Non-US companies**: Yahoo returns only ~4 years of statements, so only 3-year fundamental
  CAGRs are available, in local currency. Yahoo omits EPS for some Indian listings.
  Their TSR is in local currency (INR) and the S&P 500 in USD; add `^NSEI` for a local benchmark.
- `^SP500TR` includes dividends, so it's the fair benchmark for TSR. `^GSPC` and `FRED:SP500`
  are price-only, so they understate the market's return by about the dividend yield.

## Tests

```bash
python -m pytest -q
```

Unit tests cover CAGR maths, SEC tag merging, split adjustment, the cache TTL, the DuckDB
views, the SQL guardrails and the Ask flow, which runs against a fake Claude client.
They use a synthetic database and need no network access or API key.

## Layout

```
market_data_apis.py   data-source functions + original CLI
cagr/config.py        groups.yaml loader (Pydantic)
cagr/db.py            DuckDB schema, cache helpers, views
cagr/pipeline.py      refresh (TTL-aware fetch) + metric computation
cagr/charts.py        Plotly figures
cagr/ask.py           NL -> SQL with Claude
cagr/__main__.py      CLI
app.py                Streamlit dashboards
config/groups.yaml    company groups & settings
tests/                pytest suite
```
