"""Load and validate config/groups.yaml."""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "groups.yaml"


class CacheTTL(BaseModel):
    prices: float = 24
    fundamentals: float = 168


class LLMSettings(BaseModel):
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    max_rows: int = 1000


class Settings(BaseModel):
    db_path: str = "data/market.duckdb"
    cagr_years: list[int] = Field(default_factory=lambda: [3, 5, 10])
    benchmarks: list[str] = Field(default_factory=lambda: ["^SP500TR", "^GSPC"])
    default_benchmark: str = "^SP500TR"
    cache_ttl_hours: CacheTTL = Field(default_factory=CacheTTL)
    llm: LLMSettings = Field(default_factory=LLMSettings)


class Group(BaseModel):
    name: str
    description: str = ""
    tickers: list[str]

    @field_validator("tickers")
    @classmethod
    def _upper_unique(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for t in v:
            t = t.strip().upper()
            if t and t not in seen:
                seen.append(t)
        if not seen:
            raise ValueError("a group needs at least one ticker")
        return seen


class AppConfig(BaseModel):
    settings: Settings = Field(default_factory=Settings)
    groups: list[Group]

    @property
    def db_file(self) -> Path:
        p = Path(self.settings.db_path)
        return p if p.is_absolute() else ROOT / p

    def group(self, name: str) -> Group:
        for g in self.groups:
            if g.name == name:
                return g
        raise KeyError(name)

    def all_tickers(self) -> list[str]:
        out: list[str] = []
        for g in self.groups:
            out += [t for t in g.tickers if t not in out]
        return out


def load_config(path: Path | str = DEFAULT_CONFIG) -> AppConfig:
    """Read the YAML file. Groups may be a plain ticker list or {tickers, description}."""
    raw = yaml.safe_load(Path(path).read_text()) or {}
    groups = []
    for name, spec in (raw.get("groups") or {}).items():
        if isinstance(spec, list):
            spec = {"tickers": spec}
        groups.append(Group(name=name, **spec))
    return AppConfig(settings=Settings(**(raw.get("settings") or {})), groups=groups)
