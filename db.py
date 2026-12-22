"""Database access layer.

One small wrapper that talks to MySQL (PyMySQL) or SQLite.  All SQL in the project is written with
%s placeholders (parameterised queries only) and is portable between the two.
"""
import datetime as dt
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

try:
    import pymysql
    import pymysql.cursors
except ImportError:  # SQLite-only installs still work
    pymysql = None

BASE = Path(__file__).parent

# --- SQLite <-> Python type mapping (MySQL driver already does this natively) -------------------
sqlite3.register_adapter(dt.datetime, lambda v: v.strftime("%Y-%m-%d %H:%M:%S"))
sqlite3.register_adapter(Decimal, str)
sqlite3.register_converter("DATETIME", lambda b: dt.datetime.strptime(b.decode(), "%Y-%m-%d %H:%M:%S"))
sqlite3.register_converter("DECIMAL", lambda b: Decimal(b.decode()))

IntegrityError = (sqlite3.IntegrityError,) + ((pymysql.err.IntegrityError,) if pymysql else ())

TABLES = ["identity_verifications", "receipts", "payments", "parking_sessions", "reservations", "parking_slots",
          "parking_areas", "vehicles", "tariffs", "audit_logs", "users"]
VIEWS = ["v_area_availability", "v_available_slots", "v_active_sessions", "v_daily_revenue", "v_parking_history"]


class DB:
    def __init__(self, backend, conn):
        self.backend = backend
        self.conn = conn
        self.rowcount = 0

    @property
    def is_sqlite(self):
        return self.backend == "sqlite"

    def _prep(self, sql, lock=False):
        if self.is_sqlite:
            return sql.replace("%s", "?")
        return sql + " FOR UPDATE" if lock else sql

    def all(self, sql, params=(), lock=False):
        cur = self.conn.cursor()
        try:
            cur.execute(self._prep(sql, lock), tuple(params))
            return [dict(r) for r in cur.fetchall()]
        finally:
            cur.close()

    def one(self, sql, params=(), lock=False):
        rows = self.all(sql, params, lock)
        return rows[0] if rows else None

    def run(self, sql, params=()):
        """Execute INSERT/UPDATE/DELETE. Returns lastrowid; rowcount kept in self.rowcount."""
        cur = self.conn.cursor()
        try:
            cur.execute(self._prep(sql), tuple(params))
            self.rowcount = cur.rowcount
            return cur.lastrowid
        finally:
            cur.close()

    @contextmanager
    def transaction(self):
        """Atomic unit of work. Rolls back on any exception."""
        if self.is_sqlite:
            self.conn.execute("BEGIN IMMEDIATE")   # take the write lock up-front
        else:
            self.conn.begin()
        try:
            yield self
        except BaseException:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def connect(cfg, create_database=False):
    """cfg: any mapping with the DB_* keys (see config.as_dict())."""
    backend = cfg["DB_BACKEND"]
    if backend == "sqlite":
        conn = sqlite3.connect(cfg["SQLITE_PATH"], detect_types=sqlite3.PARSE_DECLTYPES,
                               isolation_level=None, check_same_thread=False, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return DB("sqlite", conn)
    if pymysql is None:
        raise RuntimeError("PyMySQL is not installed. Run: pip install -r requirements.txt")
    kwargs = dict(host=cfg["DB_HOST"], port=cfg["DB_PORT"], user=cfg["DB_USER"],
                  password=cfg["DB_PASSWORD"], charset="utf8mb4", autocommit=True,
                  cursorclass=pymysql.cursors.DictCursor)
    if create_database:
        conn = pymysql.connect(**kwargs)
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{cfg['DB_NAME']}` "
                        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        conn.close()
    return DB("mysql", pymysql.connect(database=cfg["DB_NAME"], **kwargs))


def schema_statements(backend):
    text = (BASE / "schema.sql").read_text(encoding="utf-8")
    text = "\n".join(l for l in text.splitlines() if not l.strip().startswith("--"))
    if backend == "sqlite":
        text = (text.replace("AUTO_INCREMENT", "AUTOINCREMENT")
                    .replace("ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci", ""))
    return [s.strip() for s in text.split(";") if s.strip()]


def drop_all(db):
    for v in VIEWS:
        db.run(f"DROP VIEW IF EXISTS {v}")
    if not db.is_sqlite:
        db.run("SET FOREIGN_KEY_CHECKS = 0")
    for t in TABLES:
        db.run(f"DROP TABLE IF EXISTS {t}")
    if not db.is_sqlite:
        db.run("SET FOREIGN_KEY_CHECKS = 1")


def create_schema(db):
    for stmt in schema_statements(db.backend):
        db.run(stmt)
