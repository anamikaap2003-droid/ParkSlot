"""Application configuration. Every value can be overridden with an environment variable
(or with Streamlit secrets - see README)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _flag(name, default="0"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


class Config:
    # "sqlite" (zero-setup, default) or "mysql" (target DBMS of the design document)
    DB_BACKEND = os.environ.get("DB_BACKEND", "mysql").lower()

    # MySQL connection (used when DB_BACKEND=mysql)
    DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.environ.get("DB_PORT", "3306"))
    DB_USER = os.environ.get("DB_USER", "root")
    DB_PASSWORD = os.environ.get("DB_PASSWORD", "12345")
    DB_NAME = os.environ.get("DB_NAME", "car_parking")

    # SQLite file (used when DB_BACKEND=sqlite)
    SQLITE_PATH = os.environ.get("SQLITE_PATH", str(BASE_DIR / "parking.db"))

    CURRENCY = "₹"

    # Map: where the map opens when no parking area has coordinates yet (default: Kozhikode, Kerala).
    MAP_DEFAULT_LAT = float(os.environ.get("MAP_DEFAULT_LAT", "11.2588"))
    MAP_DEFAULT_LON = float(os.environ.get("MAP_DEFAULT_LON", "75.7804"))

    # Optional identity verification. Off by default: nothing requires an ID.
    REQUIRE_ID_FOR_RESERVATION = _flag("REQUIRE_ID_FOR_RESERVATION")


def as_dict():
    return {k: getattr(Config, k) for k in dir(Config) if k.isupper()}
