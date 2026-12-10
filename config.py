"""Configuration loaded from environment variables (or a .env file).

Secrets never live in the code. Copy .env.example to .env and fill it in.
"""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from strategy import SCORERS, StrategyParams

load_dotenv()

GRANULARITY_SECONDS = {
    "ONE_MINUTE": 60,
    "FIVE_MINUTE": 300,
    "FIFTEEN_MINUTE": 900,
    "ONE_HOUR": 3600,
}

DEFAULT_PRODUCTS = [
    "BTC-GBP", "ETH-GBP", "LTC-GBP", "BCH-GBP", "ADA-GBP", "LINK-GBP",
    "DOT-GBP", "DOGE-GBP", "UNI-GBP", "SOL-GBP", "SHIB-GBP", "AAVE-GBP",
    "ALGO-GBP", "ATOM-GBP", "FIL-GBP", "XTZ-GBP",
]


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


@dataclass(frozen=True)
class Config:
    api_key: str
    api_secret: str
    dry_run: bool
    products: list
    granularity: str
    candle_count: int
    cycle_seconds: int
    strategy: str
    state_file: str
    log_file: str
    params: StrategyParams = field(default_factory=StrategyParams)


def load_config() -> Config:
    # Accept the original variable names too, so an existing .env keeps working.
    api_key = os.getenv("COINBASE_API_KEY") or os.getenv("api_key") or ""
    api_secret = os.getenv("COINBASE_API_SECRET") or os.getenv("api_secret") or ""
    dry_run = _env_bool("DRY_RUN", True)  # Paper mode unless you explicitly turn it off.

    raw_products = os.getenv("PRODUCTS")
    products = [p.strip().upper() for p in raw_products.split(",") if p.strip()] if raw_products else list(DEFAULT_PRODUCTS)

    granularity = os.getenv("GRANULARITY", "FIVE_MINUTE").upper()
    if granularity not in GRANULARITY_SECONDS:
        raise ValueError(f"GRANULARITY must be one of {sorted(GRANULARITY_SECONDS)}")

    strategy = os.getenv("STRATEGY", "trend").strip().lower()
    if strategy not in SCORERS:
        raise ValueError(f"STRATEGY must be one of {sorted(SCORERS)}")

    params = StrategyParams(
        buy_score=_env_int("BUY_SCORE", 2),
        sell_score=_env_int("SELL_SCORE", -2),
        stop_loss=_env_float("STOP_LOSS", 0.05),
        take_profit=_env_float("TAKE_PROFIT", 0.10),
        max_trade_fraction=_env_float("MAX_TRADE_FRACTION", 0.10),
        max_position_fraction=_env_float("MAX_POSITION_FRACTION", 0.25),
    )
    params.validate()

    cfg = Config(
        api_key=api_key,
        api_secret=api_secret,
        dry_run=dry_run,
        products=products,
        granularity=granularity,
        candle_count=_env_int("CANDLE_COUNT", 120),
        strategy=strategy,
        cycle_seconds=_env_int("CYCLE_SECONDS", 300),
        state_file=os.getenv("STATE_FILE", "bot_state.json"),
        log_file=os.getenv("LOG_FILE", "bot.log"),
        params=params,
    )

    if not cfg.dry_run and not (cfg.api_key and cfg.api_secret):
        raise ValueError("DRY_RUN is off but COINBASE_API_KEY / COINBASE_API_SECRET are not set.")
    return cfg
