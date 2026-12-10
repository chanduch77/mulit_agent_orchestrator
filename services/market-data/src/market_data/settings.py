from __future__ import annotations

from pydantic import Field, SecretStr

from py_common.settings import ServiceSettings


class MarketDataSettings(ServiceSettings):
    service_name: str = "market-data"
    db_schema: str | None = "market"

    sec_user_agent: str = ""
    massive_api_key: SecretStr = SecretStr("")
    massive_base_url: str = "https://api.massive.com"
    massive_min_interval_s: float = Field(default=12.5, ge=0)   # free plan: 5 calls/minute
    tiingo_api_key: SecretStr = SecretStr("")
    tiingo_base_url: str = "https://api.tiingo.com"
    tiingo_monthly_symbol_cap: int = Field(default=500, ge=1)

    # how far back whole-market daily bars go (free Massive plan: ~2 years)
    market_history_days: int = Field(default=730, ge=1)
    # long history (Tiingo) for watch-listed tickers, e.g. peer-group members
    long_history_years: int = Field(default=10, ge=1, le=40)
