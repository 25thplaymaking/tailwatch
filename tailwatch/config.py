"""Settings, read from the environment and an optional .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Fill os.environ from a simple KEY=VALUE .env file. Real env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1]:
            value = value[1:-1]
        elif value.startswith("#"):
            value = ""
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value


def _num(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


@dataclass(frozen=True)
class Settings:
    coingecko_key: str
    coingecko_plan: str  # "pro", "demo" or "public"
    solana_rpc: str
    discord_webhook: str
    anthropic_key: str
    anthropic_model: str
    scan_limit: int
    min_liquidity_usd: float
    grade_after_hours: float
    exclude_dexes: frozenset[str]
    data_dir: Path


def load(env_file: str | os.PathLike | None = None) -> Settings:
    _load_dotenv(Path(env_file) if env_file else Path.cwd() / ".env")
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    # No key means the keyless GeckoTerminal API, whatever COINGECKO_PLAN says.
    plan = (os.environ.get("COINGECKO_PLAN", "").strip().lower() or "pro") if key else "public"
    if plan not in {"pro", "demo", "public"}:
        raise SystemExit(f"COINGECKO_PLAN must be pro, demo or public, not {plan!r}")
    return Settings(
        coingecko_key=key,
        coingecko_plan=plan,
        solana_rpc=os.environ.get("SOLANA_RPC_URL", "").strip() or "https://api.mainnet-beta.solana.com",
        discord_webhook=os.environ.get("DISCORD_WEBHOOK_URL", "").strip(),
        anthropic_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        anthropic_model=os.environ.get("ANTHROPIC_MODEL", "").strip() or "claude-haiku-5-5",
        scan_limit=int(_num("SCAN_LIMIT", 8)),
        min_liquidity_usd=_num("MIN_LIQUIDITY_USD", 1000),
        grade_after_hours=_num("GRADE_AFTER_HOURS", 24),
        exclude_dexes=frozenset(d.strip() for d in os.environ.get("EXCLUDE_DEXES", "").split(",") if d.strip()),
        data_dir=Path(os.environ.get("TAILWATCH_DATA", "").strip() or "data"),
    )
