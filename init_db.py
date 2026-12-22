"""Create the database, tables, views and demo data.

    python init_db.py            # create (only if tables are missing) and seed
    python init_db.py --reset    # DROP everything and start fresh
    python init_db.py --no-demo  # schema + tariffs + admin only

The Streamlit app also calls ensure_database() on start-up, so for SQLite you can skip this script entirely.
"""
import argparse
import sys

from werkzeug.security import generate_password_hash

import db as database
from config import as_dict
from services import now

DEMO_USERS = [
    ("System Admin",    "admin@parking.local",    "9000000001", "Admin@123",    "ADMIN"),
    ("Parking Staff",   "staff@parking.local",    "9000000002", "Staff@123",    "PARKING_STAFF"),
    ("Demo Customer",   "customer@parking.local", "9000000003", "Customer@123", "CUSTOMER"),
]
TARIFFS = [("CAR", 40, 300, 10), ("BIKE", 20, 150, 10), ("VAN", 60, 450, 10), ("OTHER", 50, 350, 10)]


def seed(db, demo=True):
    with db.transaction():
        for vt, rate, cap, grace in TARIFFS:
            db.run("INSERT INTO tariffs (vehicle_type, rate_per_hour, daily_max, grace_minutes, updated_at) VALUES (%s,%s,%s,%s,%s)",
                   (vt, rate, cap, grace, now()))
        users = DEMO_USERS if demo else DEMO_USERS[:1]
        ids = {}
        for name, email, phone, pw, role in users:
            ids[role] = db.run("INSERT INTO users (full_name,email,phone,password_hash,role,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                               (name, email, phone, generate_password_hash(pw), role, now()))
        if not demo:
            return
        # Coordinates are approximate demo positions around Kozhikode - an admin can move them on the map
        # (Admin -> Parking areas) or edit them for the real car parks.
        for area, loc, desc, lat, lon, plan in [
            ("Mananchira Lot", "Mananchira Square, Kozhikode", "Central lot - cars, vans and EV charging", 11.2494, 75.7804,
             [("G", 1, 8, "REGULAR", "CAR"), ("GA", 1, 2, "ACCESSIBLE", "CAR"), ("GE", 1, 2, "EV", "CAR"), ("GV", 1, 2, "REGULAR", "VAN")]),
            ("Beach Road Lot", "Beach Road, Kozhikode", "Covered parking near the beach", 11.2588, 75.7656,
             [("B", 1, 8, "REGULAR", "CAR"), ("BK", 1, 6, "REGULAR", "BIKE")]),
            ("Railway Station Lot", "Near Kozhikode railway station", "Short-stay lot", 11.2434, 75.7838,
             [("R", 1, 6, "REGULAR", "CAR"), ("RK", 1, 8, "REGULAR", "BIKE")]),
        ]:
            aid = db.run("INSERT INTO parking_areas (area_name,location,description,latitude,longitude) VALUES (%s,%s,%s,%s,%s)",
                         (area, loc, desc, lat, lon))
            for prefix, start, count, stype, vtype in plan:
                for n in range(start, start + count):
                    db.run("INSERT INTO parking_slots (area_id,slot_number,slot_type,vehicle_type) VALUES (%s,%s,%s,%s)",
                           (aid, f"{prefix}-{n:02d}", stype, vtype))
        db.run("INSERT INTO vehicles (user_id,registration_no,vehicle_type,model,colour,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
               (ids["CUSTOMER"], "KL11AB1234", "CAR", "Hyundai i20", "White", now()))
        db.run("INSERT INTO vehicles (user_id,registration_no,vehicle_type,model,colour,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
               (ids["CUSTOMER"], "KL11CD5678", "BIKE", "Honda Activa", "Black", now()))


def tables_exist(db, cfg):
    if db.is_sqlite:
        return db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='users'") is not None
    return db.one("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema=%s AND table_name='users'",
                  (cfg["DB_NAME"],))["n"] > 0


def ensure_database(cfg=None, demo=True):
    """Create the database/tables and seed them if they do not exist yet. Safe to call on every start-up."""
    cfg = cfg or as_dict()
    db = database.connect(cfg, create_database=True)
    try:
        if not tables_exist(db, cfg):
            database.create_schema(db)
            seed(db, demo=demo)
            return True
        return False
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--no-demo", action="store_true")
    args = ap.parse_args()
    cfg = as_dict()
    try:
        db = database.connect(cfg, create_database=True)
    except Exception as exc:
        sys.exit(f"Could not connect to {cfg['DB_BACKEND']}: {exc}\nCheck DB_HOST / DB_USER / DB_PASSWORD (see README).")
    if args.reset:
        database.drop_all(db)
    elif tables_exist(db, cfg):
        print("Tables already exist - nothing to do (use --reset to rebuild).")
        return
    database.create_schema(db)
    seed(db, demo=not args.no_demo)
    print("Database ready.")
    if not args.no_demo:
        print("Demo logins:")
        for _n, email, _p, pw, role in DEMO_USERS:
            print(f"  {role:<14} {email:<26} {pw}")
        print("Change these passwords before any real use.")


if __name__ == "__main__":
    main()
