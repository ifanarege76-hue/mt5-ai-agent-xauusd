"""Configuration loader with zero external dependencies."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from a .env file without overriding os.environ."""
    env_path = path or (BASE_DIR / ".env")
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class AppConfig:
    host: str
    port: int
    gemini_api_key: str
    gemini_model: str
    data_provider: str
    twelvedata_api_key: str
    execution_mode: str
    allow_live_trading: bool
    metaapi_token: str
    metaapi_account_id: str
    metaapi_region: str
    symbol: str
    default_timeframe: str
    initial_balance: float
    risk_percent: float
    max_daily_loss_percent: float
    max_open_positions: int
    min_rr_ratio: float
    min_confidence: float
    cooldown_minutes: int
    max_lot: float
    db_path: Path

    @classmethod
    def from_env(cls) -> "AppConfig":
        load_dotenv()
        db_raw = os.environ.get("DB_PATH", "")
        db_path = Path(db_raw) if db_raw else BASE_DIR / "data" / "agent.db"
        return cls(
            host=os.environ.get("HOST", "0.0.0.0"),
            port=_env_int("PORT", 8080),
            gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
            data_provider=os.environ.get("DATA_PROVIDER", "auto").strip().lower() or "auto",
            twelvedata_api_key=os.environ.get("TWELVEDATA_API_KEY", "").strip(),
            execution_mode=os.environ.get("EXECUTION_MODE", "dry_run").strip().lower() or "dry_run",
            allow_live_trading=_env_bool("ALLOW_LIVE_TRADING", False),
            metaapi_token=os.environ.get("METAAPI_TOKEN", "").strip(),
            metaapi_account_id=os.environ.get("METAAPI_ACCOUNT_ID", "").strip(),
            metaapi_region=os.environ.get("METAAPI_REGION", "new-york").strip() or "new-york",
            symbol=os.environ.get("SYMBOL", "XAUUSD").strip().upper() or "XAUUSD",
            default_timeframe=os.environ.get("DEFAULT_TIMEFRAME", "M15").strip().upper() or "M15",
            initial_balance=_env_float("INITIAL_BALANCE", 1000.0),
            risk_percent=_env_float("RISK_PERCENT", 1.0),
            max_daily_loss_percent=_env_float("MAX_DAILY_LOSS_PERCENT", 3.0),
            max_open_positions=_env_int("MAX_OPEN_POSITIONS", 1),
            min_rr_ratio=_env_float("MIN_RR_RATIO", 1.5),
            min_confidence=_env_float("MIN_CONFIDENCE", 0.65),
            cooldown_minutes=_env_int("COOLDOWN_MINUTES", 15),
            max_lot=_env_float("MAX_LOT", 0.50),
            db_path=db_path,
        )

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_metaapi(self) -> bool:
        return bool(self.metaapi_token and self.metaapi_account_id)
