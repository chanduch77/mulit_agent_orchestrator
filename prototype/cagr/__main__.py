"""CLI:  python -m cagr refresh [--group "US Banks"] [--force]
         python -m cagr show [--group "US Big Tech"] [--years 5]
"""
from __future__ import annotations

import argparse
import logging
import sys

from dotenv import load_dotenv

from cagr import db
from cagr.config import load_config
from cagr.pipeline import refresh


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
    ap = argparse.ArgumentParser(prog="python -m cagr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refresh", help="download stale data and recompute metrics")
    r.add_argument("--group", action="append", help="limit to a group (repeatable)")
    r.add_argument("--force", action="store_true", help="ignore the cache TTL")
    s = sub.add_parser("show", help="print the metrics table")
    s.add_argument("--group")
    s.add_argument("--years", type=int, default=5)
    a = ap.parse_args(argv)

    cfg = load_config()
    if a.cmd == "refresh":
        out = refresh(cfg, a.group, a.force)
        logging.info("refreshed prices=%d fundamentals=%d", len(out["prices"]), len(out["fundamentals"]))
        return 0
    y = a.years
    with db.session(cfg.db_file, read_only=True) as con:
        q = f"""SELECT group_name, ticker, name, tsr_cagr_{y}y, revenue_cagr_{y}y,
                       net_income_cagr_{y}y, eps_cagr_{y}y, excess_tsr_{y}y
                FROM group_metrics {'WHERE group_name = ?' if a.group else ''}
                ORDER BY group_name, tsr_cagr_{y}y DESC NULLS LAST"""
        df = con.execute(q, [a.group] if a.group else []).df()
    sys.stdout.write(df.to_string(index=False, float_format="{:.1%}".format) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
