"""Shared fixtures: a small synthetic DuckDB so tests never touch the network."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cagr import db
from cagr.config import AppConfig, Group, Settings
from cagr.pipeline import compute_metrics


@pytest.fixture
def cfg(tmp_path: Path) -> AppConfig:
    return AppConfig(
        settings=Settings(db_path=str(tmp_path / "test.duckdb"), benchmarks=["^SP500TR"], default_benchmark="^SP500TR"),
        groups=[Group(name="Banks", tickers=["AAA", "BBB"]), Group(name="Tech", tickers=["CCC"])],
    )


@pytest.fixture
def seeded(cfg: AppConfig) -> AppConfig:
    """Ten years of daily prices growing at known rates + annual fundamentals."""
    dates = pd.bdate_range("2016-12-01", "2026-12-01")
    t = (dates - dates[0]).days / 365.25
    rates = {"AAA": 0.10, "BBB": 0.05, "CCC": 0.20, "^SP500TR": 0.08}
    with db.session(cfg.db_file) as con:
        db.save_groups(con, {g.name: g.tickers for g in cfg.groups})
        for tk, r in rates.items():
            db.save_prices(con, tk, pd.Series(100 * (1 + r) ** np.asarray(t), index=dates))
            db.save_company(con, tk, f"{tk} Corp", "USD", "sec")
        ends = pd.date_range("2016-12-31", periods=10, freq="YE")
        for tk, g in {"AAA": 0.07, "BBB": 0.02, "CCC": 0.30}.items():
            vals = 1000 * (1 + g) ** np.arange(10)
            db.save_fundamentals(con, tk, {"revenue": pd.Series(vals, index=ends),
                                           "net_income": pd.Series(vals / 10, index=ends),
                                           "eps_diluted": pd.Series(vals / 1000, index=ends)}, "sec")
        compute_metrics(con, list(rates), cfg.settings.cagr_years)
        db.create_views(con, cfg.settings.cagr_years, cfg.settings.default_benchmark)
    return cfg
