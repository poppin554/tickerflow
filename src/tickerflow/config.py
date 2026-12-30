import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

DEFAULT_SYMBOLS = "AAPL,MSFT,AMD"


def parse_symbols(raw: str) -> list[str]:
    """'aapl, msft' -> ['AAPL', 'MSFT']; blank entries are dropped."""
    return [s.strip().upper() for s in (raw or "").split(",") if s.strip()]


@dataclass
class Settings:
    api_key: str
    db_host: str = 'localhost'
    db_port: int = 5432
    db_name: str = 'tickerflow'
    db_user: str = 'postgres'
    db_password: str = ''
    symbols: list[str] = field(default_factory=list)

    @property

    def db_url(self):
        return f"postgresql://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}"

def load_settings():
    return Settings(
        api_key=os.environ["MARKET_API_KEY"],  # crashes loudly if missing — good
        db_host=os.environ.get("TICKERFLOW_DB_HOST", "localhost"),
        db_password=os.environ.get("DB_PASSWORD",""),
        symbols=parse_symbols(os.environ.get("TICKERFLOW_SYMBOLS", DEFAULT_SYMBOLS)))