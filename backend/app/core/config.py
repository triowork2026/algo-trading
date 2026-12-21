from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


# Brokers that run on the built-in simulator: no connection to a real broker, all data synthetic.
SIMULATED_BROKERS = ("mock", "zerodha", "upstox")
KNOWN_BROKERS = SIMULATED_BROKERS + ("dhan",)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    database_url: str = "postgresql+psycopg://algo:devpass@127.0.0.1:55432/algotrade"
    redis_url: str = "redis://127.0.0.1:6379/0"
    secret_key: str = Field(default="change-me-dev-only-0123456789abcdef", min_length=16)
    # Fernet key (urlsafe base64, 32 bytes) for broker credential encryption
    encryption_key: str = ""
    access_token_minutes: int = 60
    cookie_secure: bool = False
    login_max_attempts: int = 5
    login_window_seconds: int = 300
    # Live trading is OFF unless explicitly enabled AND compliance gate is satisfied.
    live_trading_enabled: bool = False
    demo_mode: bool = True
    postback_secret: str = ""        # empty = broker postback endpoint disabled
    signal_max_age_s: int = 300      # manual approval of an older signal is refused
    bracket_entry_buffer_pct: float = 0.3   # marketable-limit buffer for bracket entries (bounded slippage)
    broker: str = "mock"
    # Python strategy editor: OFF by default. When off the UI hides everything Python-related and the API refuses to create Python strategies.
    python_ui_enabled: bool = False
    # DhanHQ (secrets come from env only; never committed, never logged)
    dhan_client_id: str = ""
    dhan_access_token: str = ""
    # Live market feed (read-only). Needs a token with the Data API plan; the sandbox has no feed. Kept separate from the order token.
    dhan_feed_client_id: str = ""
    dhan_feed_access_token: str = ""
    # Dhan tokens last 24 h. Renewed tokens are kept (encrypted with ENCRYPTION_KEY when set) in this directory.
    token_store_dir: str = "data/tokens"
    token_renew_before_hours: float = 6.0
    feed_symbols: str = ""           # extra symbols to stream, e.g. "NSE:RELIANCE,NSE:TCS" (open positions and risk allow-list are added)
    dhan_env: str = "sandbox"  # sandbox | production (production also requires LIVE_TRADING_ENABLED=true)

    @property
    def is_simulated(self) -> bool:
        return self.broker in SIMULATED_BROKERS

    def assert_production_safe(self) -> None:
        if self.broker not in KNOWN_BROKERS:
            raise RuntimeError(f"unknown BROKER {self.broker!r}; use one of {', '.join(KNOWN_BROKERS)}")
        if self.env == "production":
            if self.secret_key.startswith("change-me"):
                raise RuntimeError("SECRET_KEY must be set in production")
            if not self.encryption_key:
                raise RuntimeError("ENCRYPTION_KEY must be set in production")
            if not self.cookie_secure:
                raise RuntimeError("COOKIE_SECURE must be true in production")
            if len(self.secret_key) < 32:
                raise RuntimeError("SECRET_KEY must be at least 32 characters in production")
            if self.demo_mode:
                raise RuntimeError("DEMO_MODE must be false in production (demo data must never appear in real views)")
            if self.live_trading_enabled and self.broker != "dhan":
                raise RuntimeError("LIVE_TRADING_ENABLED requires a real broker (BROKER=dhan)")
            if self.broker == "dhan" and not (self.dhan_client_id and self.dhan_access_token):
                raise RuntimeError("BROKER=dhan requires DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN")
            if self.dhan_feed_access_token and not self.dhan_feed_client_id:
                raise RuntimeError("DHAN_FEED_ACCESS_TOKEN requires DHAN_FEED_CLIENT_ID")
            if self.postback_secret and len(self.postback_secret) < 24:
                raise RuntimeError("POSTBACK_SECRET must be at least 24 characters")


@lru_cache
def get_settings() -> Settings:
    return Settings()
