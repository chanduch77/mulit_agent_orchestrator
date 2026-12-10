"""Analyst console (interim UI until the Next.js app in phase 4). Talks only to the gateway.

    streamlit run apps/console/app.py   (GATEWAY_URL defaults to http://localhost:8000)
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import altair as alt
import httpx
import pandas as pd
import streamlit as st

GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:8000").rstrip("/")
STAGES = ["uploaded", "reading_pages", "finding_tables", "indexing", "ready"]
STAGE_LABEL = {"uploaded": "Uploading", "reading_pages": "Reading pages", "finding_tables": "Finding tables",
               "indexing": "Indexing", "ready": "Ready", "failed": "Failed"}

st.set_page_config(page_title="AI Financial Analyst", page_icon="📈", layout="wide")


@st.cache_resource
def http() -> httpx.Client:
    return httpx.Client(base_url=GATEWAY, timeout=300)


def api(method: str, path: str, **kw: Any) -> Any:
    try:
        r = http().request(method, path, **kw)
    except httpx.HTTPError as e:
        st.error(f"Gateway not reachable at {GATEWAY}: {e}")
        st.stop()
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise RuntimeError(f"{r.status_code}: {detail}")
    if r.status_code == 204:
        return None
    return r.json() if "json" in r.headers.get("content-type", "") else r.content


def pct(v: Any) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


# ------------------------------------------------------------------ sidebar
st.sidebar.title("📈 AI Financial Analyst")
page = st.sidebar.radio("Go to", ["💬 Ask the analyst", "📄 Documents", "🏢 Companies", "⚙️ Data pipeline"])
st.sidebar.caption("Answers finance & stock-market questions only. Data: SEC EDGAR, Massive, Tiingo.")


def documents() -> list[dict[str, Any]]:
    try:
        return list(api("GET", "/v1/documents"))
    except RuntimeError:
        return []


# ------------------------------------------------------------------ chat
def render_answer(msg: dict[str, Any]) -> None:
    text = msg["content"]
    cites = {c["id"]: c for c in msg.get("citations", [])}
    numbering = {cid: i + 1 for i, cid in enumerate(cites)}
    text = re.sub(r"\[c:([0-9a-fA-F-]+)\]", lambda m: f" **[{numbering.get(m.group(1), '?')}]**", text)
    if msg.get("refused"):
        st.warning(text, icon="🛡️")
    else:
        st.markdown(text)
    if cites:
        with st.expander(f"Sources ({len(cites)})", expanded=False):
            for cid, c in cites.items():
                st.markdown(f"**[{numbering[cid]}] {c['filename']} — page {c['page']}**"
                            + (f" · _{c['section']}_" if c.get("section") else ""))
                st.caption(c["quote"])
                if st.toggle("Show page", key=f"pg-{msg['id']}-{cid}"):
                    st.image(api("GET", f"/v1/documents/{c['document_id']}/pages/{c['page']}"))
    if msg.get("steps"):
        with st.expander("How this answer was produced", expanded=False):
            scope = msg.get("scope") or {}
            st.write(f"Scope check: **{scope.get('category', '?')}** ({scope.get('source', '?')}) — {scope.get('reason', '')}")
            for t in msg.get("tool_calls", []):
                st.write(f"{'✅' if t['ok'] else '⚠️'} `{t['name']}` {t['input']} · {t['ms']} ms")
            if msg.get("unverified_numbers"):
                st.write(f"Numbers that could not be verified: {msg['unverified_numbers']}")
            st.caption(f"Tokens: {msg.get('usage', {})}")


if page == "💬 Ask the analyst":
    st.header("Ask the analyst")
    docs = [d for d in documents() if d["status"] == "ready"]
    labels = {d["id"]: f"{d['filename']} ({d.get('ticker') or d.get('doc_type') or 'doc'})" for d in docs}
    scope_docs = st.multiselect("Answer from these documents (optional)", options=list(labels),
                                format_func=lambda i: labels[i])
    if "chat" not in st.session_state:
        st.session_state.chat = []
    if st.button("New conversation"):
        st.session_state.chat = []
    for m in st.session_state.chat:
        with st.chat_message(m["role"]):
            render_answer(m) if m["role"] == "assistant" else st.markdown(m["content"])
    examples = ["What is Tapestry's 5-year TSR versus the S&P 500?",
                "Compare revenue CAGR and net margin for the US Fashion & Luxury group over 5 years",
                "Summarise the key financial highlights in my uploaded report, with page references"]
    st.caption("Try: " + " · ".join(f"“{e}”" for e in examples))
    if prompt := st.chat_input("Ask about a company, the stock market, or your documents"):
        st.session_state.chat.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"), st.spinner("Analysing…"):
            history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.chat[:-1]][-10:]
            try:
                res = api("POST", "/v1/chat", json={"message": prompt, "history": history, "document_ids": scope_docs})
            except RuntimeError as e:
                st.error(str(e))
                st.stop()
            msg = {"role": "assistant", "content": res["answer"], "id": res["session_id"], **res}
            st.session_state.chat.append(msg)
            render_answer(msg)

# ------------------------------------------------------------------ documents
elif page == "📄 Documents":
    st.header("Documents")
    up = st.file_uploader("Upload financial PDFs (annual report, 10-K, shareholder letter, transcript…)",
                          type=["pdf"], accept_multiple_files=True)
    if up and st.button(f"Upload {len(up)} file(s)", type="primary"):
        for f in up:
            try:
                res = api("POST", "/v1/documents", files={"file": (f.name, f.getvalue(), "application/pdf")})
                st.success(f"{f.name}: {'already uploaded' if res.get('duplicate') else 'uploaded'}")
            except RuntimeError as e:
                st.error(f"{f.name}: {e}")
    docs = documents()
    if not docs:
        st.info("No documents yet. Upload a PDF above.")
    busy = False
    for d in docs:
        stage = d.get("stage") or d["status"]
        with st.container(border=True):
            c1, c2, c3 = st.columns([5, 3, 2])
            c1.markdown(f"**{d['filename']}**  \n{d.get('company_name') or 'Company not detected'}"
                        f"{' (' + d['ticker'] + ')' if d.get('ticker') else ''} · {d.get('doc_type') or '—'}"
                        f" · FY{d.get('fiscal_year') or '?'} · {d.get('page_count') or '?'} pages")
            if d["status"] == "failed":
                c2.error(f"Failed: {d.get('error')}")
            elif d["status"] == "ready":
                c2.success(f"Ready · {d['chunk_count']} passages · {d['table_count']} tables")
            else:
                busy = True
                idx = STAGES.index(stage) if stage in STAGES else 0
                c2.progress((idx + 1) / len(STAGES), text=STAGE_LABEL.get(stage, stage))
            if c3.button("Delete", key=f"del-{d['id']}"):
                api("DELETE", f"/v1/documents/{d['id']}")
                st.rerun()
            if d["status"] == "ready":
                with st.expander("Preview & tables"):
                    n = st.number_input("Page", 1, max(1, d.get("page_count") or 1), 1, key=f"p-{d['id']}")
                    st.image(api("GET", f"/v1/documents/{d['id']}/pages/{n}"))
                    tables = api("GET", f"/v1/documents/{d['id']}/tables")
                    st.caption(f"{len(tables)} tables found")
                    for t in tables[:20]:
                        st.markdown(f"Page {t['page']} — {t.get('title') or ''}")
                        st.dataframe(pd.DataFrame(t["rows"], columns=[c or f"col{i}" for i, c in enumerate(t["columns"])])
                                     if t["rows"] else pd.DataFrame(), use_container_width=True)
    if busy:
        time.sleep(2)
        st.rerun()

# ------------------------------------------------------------------ companies
elif page == "🏢 Companies":
    st.header("Companies (NYSE + Nasdaq)")
    tab_company, tab_groups = st.tabs(["Company", "Peer groups"])
    with tab_company:
        q = st.text_input("Search by ticker or name", "TPR")
        matches = api("GET", "/v1/market/companies", params={"q": q, "limit": 20}) if q else []
        if not matches:
            st.info("No match. The company list loads on first start (Data pipeline page).")
        else:
            pick = st.selectbox("Company", matches, format_func=lambda c: f"{c['ticker']} — {c['name']} ({c['exchange']})")
            ticker = pick["ticker"]
            with st.spinner(f"Computing metrics for {ticker}…"):
                try:
                    m = api("GET", f"/v1/analytics/companies/{ticker}/metrics")
                except RuntimeError as e:
                    st.error(str(e))
                    st.stop()
            st.caption(f"As of {m['as_of']} · prices: {m['price_source'] or 'none yet'} ({m['price_history_days']} days)"
                       f" · fundamentals: {m['fundamentals_status']}")
            rows = [x for x in m["metrics"] if x["window_years"] > 0]
            if rows:
                df = pd.DataFrame(rows)
                table = df.pivot_table(index="metric", columns="window_years", values="value", aggfunc="first")
                table.columns = [f"{c}y" for c in table.columns]
                order = ["tsr_cagr", "benchmark_tsr_cagr", "excess_tsr_cagr", "price_cagr", "revenue_cagr",
                         "net_income_cagr", "eps_diluted_cagr", "operating_income_cagr", "operating_cash_flow_cagr"]
                table = table.reindex([o for o in order if o in table.index])
                st.dataframe(table.map(pct), use_container_width=True)
                warn = [f"{x['metric']} {x['window_years']}y: {'; '.join(x['issues'])}" for x in rows
                        if x["quality_status"] != "ok" and x["issues"]]
                if warn:
                    with st.expander(f"Data-quality notes ({len(warn)})"):
                        st.write("\n".join(f"- {w}" for w in warn))
            margins = [x for x in m["metrics"] if x["window_years"] == 0]
            if margins:
                cols = st.columns(len(margins))
                for col, x in zip(cols, margins, strict=False):
                    col.metric(x["metric"].replace("_", " ").title(), pct(x["value"]),
                               help=f"FY ending {x['inputs']['series'][-1]['period_end']}, as reported to the SEC")
            prices = api("GET", f"/v1/market/companies/{ticker}/prices")
            if prices["rows"]:
                pdf = pd.DataFrame(prices["rows"])
                pdf["date"] = pd.to_datetime(pdf["date"])
                long = pdf.melt("date", ["close", "adj_close"], var_name="series", value_name="price")
                long["series"] = long["series"].map({"close": "Close", "adj_close": "Adjusted close (total return)"})
                st.altair_chart(alt.Chart(long).mark_line(strokeWidth=2).encode(
                    x=alt.X("date:T", title=None), y=alt.Y("price:Q", title="USD"),
                    color=alt.Color("series:N", scale=alt.Scale(range=["#2a6fdb", "#d9822b"]),
                                    legend=alt.Legend(orient="top", title=None)),
                    tooltip=["date:T", "series:N", alt.Tooltip("price:Q", format=",.2f")]).properties(height=320),
                    use_container_width=True)
                if prices["source"] == "massive":
                    if st.button("Load 10-year history for this ticker"):
                        api("POST", f"/v1/market/companies/{ticker}/prices:refresh")
                        st.info("Started; refresh in a minute.")
            facts = api("GET", f"/v1/fundamentals/companies/{ticker}/facts",
                        params={"metrics": "revenue,operating_income,net_income,eps_diluted,operating_cash_flow"})
            if facts["facts"]:
                fdf = pd.DataFrame(facts["facts"])
                wide = fdf.pivot_table(index="fiscal_year", columns="metric", values="value", aggfunc="last").tail(10)
                st.subheader("Annual figures (SEC 10-K, as reported)")
                st.dataframe(wide.style.format("{:,.2f}"), use_container_width=True)
    with tab_groups:
        groups = api("GET", "/v1/market/peer-groups")
        if groups:
            g = st.selectbox("Peer group", [x["name"] for x in groups])
            w = st.select_slider("Window (years)", [1, 3, 5, 10], 5)
            with st.spinner("Computing…"):
                res = api("GET", f"/v1/analytics/peer-groups/{g}/metrics", params={"window": w})
            if res["companies"]:
                df = pd.DataFrame(res["companies"]).set_index("ticker")
                cols = [c for c in ["tsr_cagr", "excess_tsr_cagr", "price_cagr", "revenue_cagr", "net_income_cagr",
                                    "eps_diluted_cagr", "net_margin", "operating_margin"] if c in df.columns]
                st.dataframe(df[cols].map(pct), use_container_width=True)
                st.caption("Median: " + ", ".join(f"{k} {pct(v)}" for k, v in res["median"].items() if v is not None))
            if res["errors"]:
                st.warning(res["errors"])

# ------------------------------------------------------------------ pipeline
else:
    st.header("Data pipeline")
    c1, c2 = st.columns(2)
    try:
        ms = api("GET", "/v1/market/stats")
        c1.subheader("Market data")
        c1.json(ms)
    except RuntimeError as e:
        c1.error(str(e))
    try:
        fs = api("GET", "/v1/fundamentals/stats")
        c2.subheader("Fundamentals (SEC)")
        c2.json(fs)
    except RuntimeError as e:
        c2.error(str(e))
    st.subheader("Run a job")
    b = st.columns(5)
    for col, job in zip(b, ["universe", "corporate_actions", "history", "daily_prices"], strict=False):
        if col.button(job):
            st.toast(str(api("POST", f"/v1/market/jobs/{job}", json={"params": {}})))
    if b[4].button("fundamentals backfill"):
        try:
            st.toast(str(api("POST", "/v1/fundamentals/jobs/backfill")))
        except RuntimeError as e:
            st.warning(str(e))
    st.subheader("Recent runs")
    runs = api("GET", "/v1/market/jobs", params={"limit": 15})
    st.dataframe(pd.DataFrame(runs)[["id", "job", "source", "status", "rows_written", "progress", "started_at",
                                     "finished_at", "error"]] if runs else pd.DataFrame(), use_container_width=True)
    fruns = api("GET", "/v1/fundamentals/jobs", params={"limit": 5})
    if fruns:
        st.dataframe(pd.DataFrame(fruns), use_container_width=True)
