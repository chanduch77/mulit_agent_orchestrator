from pathlib import Path

import pytest

from cagr import db
from cagr.config import load_config


def test_group_metrics_view(seeded):
    with db.session(seeded.db_file, read_only=True) as con:
        df = con.execute("SELECT * FROM group_metrics ORDER BY ticker").df().set_index("ticker")
    assert list(df.index) == ["AAA", "BBB", "CCC"]  # benchmark not in groups
    assert df.loc["AAA", "tsr_cagr_5y"] == pytest.approx(0.10, abs=2e-3)
    assert df.loc["CCC", "revenue_cagr_3y"] == pytest.approx(0.30, abs=1e-3)
    assert df.loc["AAA", "excess_tsr_5y"] == pytest.approx(0.02, abs=3e-3)


def test_cache_ttl(cfg):
    with db.session(cfg.db_file) as con:
        assert db.is_stale(con, "AAA", "prices", 24)
        db.log_fetch(con, "AAA", "prices")
        assert not db.is_stale(con, "AAA", "prices", 24)
        assert db.is_stale(con, "AAA", "prices", 0)


def test_save_groups_mirrors_config(cfg):
    with db.session(cfg.db_file) as con:
        db.save_groups(con, {"A": ["X", "Y"]})
        db.save_groups(con, {"B": ["Z"]})
        assert con.execute("SELECT * FROM company_groups").fetchall() == [("B", "Z")]


def test_repo_config_loads():
    cfg = load_config(Path(__file__).parent.parent / "config" / "groups.yaml")
    names = [g.name for g in cfg.groups]
    assert {"US Big Tech", "Indian IT", "US Banks"} <= set(names)
    assert "TCS.NS" in cfg.group("Indian IT").tickers
    assert cfg.settings.cagr_years == [3, 5, 10]
