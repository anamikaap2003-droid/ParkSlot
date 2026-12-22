import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Must be set before config.py is imported: tests use their own throw-away SQLite file.
_TMP = tempfile.mkdtemp(prefix="parking_test_")
os.environ["DB_BACKEND"] = "sqlite"
os.environ["SQLITE_PATH"] = os.path.join(_TMP, "test.db")

import pytest  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import db as database  # noqa: E402
import init_db  # noqa: E402
from config import as_dict  # noqa: E402

STAFF = "staff@parking.local"
CUST = "customer@parking.local"
ADMIN = "admin@parking.local"


@pytest.fixture()
def dbc():
    """Fresh seeded database for every test; yields an open connection."""
    conn = database.connect(as_dict())
    database.drop_all(conn)
    database.create_schema(conn)
    init_db.seed(conn)
    yield conn
    conn.close()


def run_page(page, email, **session):
    """Render one page function as `email` and return the AppTest (already run once)."""
    os.environ["PAGE"], os.environ["USER_EMAIL"] = page, email
    at = AppTest.from_file(str(ROOT / "tests" / "page_harness.py"), default_timeout=60)
    for k, v in session.items():
        at.session_state[k] = v
    return at.run()


def rerun(at, page, email):
    os.environ["PAGE"], os.environ["USER_EMAIL"] = page, email
    return at.run()
