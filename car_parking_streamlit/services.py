"""Business logic (service layer).

Every rule from the design document that is not purely declarative lives here: role-independent
workflow rules, charge calculation, reservation overlap checks, entry/exit transactions.
The Streamlit pages call these functions; pages never write SQL.
"""
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from math import asin, ceil, cos, radians, sin, sqrt

from werkzeug.security import check_password_hash, generate_password_hash

import db as database
import identity
from config import Config

VEHICLE_TYPES = ("CAR", "BIKE", "VAN", "OTHER")
SLOT_TYPES = ("REGULAR", "RESERVED", "ACCESSIBLE", "EV")
PAY_METHODS = ("CASH", "CARD", "UPI", "OTHER")
ROLES = ("ADMIN", "PARKING_STAFF", "CUSTOMER")
RESERVATION_BUFFER_MIN = 60      # walk-ins avoid slots booked to start within this window
MAX_RESERVATION_HOURS = 72

# Optional ID check: when True, a customer needs a VERIFIED identity before reserving. Off by default.
REQUIRE_ID_FOR_RESERVATION = Config.REQUIRE_ID_FOR_RESERVATION

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ServiceError(Exception):
    """A rule violation that is safe to show to the user."""


# ----------------------------------------------------------------------------- helpers
def now():
    return datetime.now().replace(microsecond=0)


def D(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def norm_reg(value):
    return re.sub(r"[\s-]+", "", (value or "").upper())


def check_reg(reg):
    if not re.fullmatch(r"[A-Z0-9]{4,15}", reg):
        raise ServiceError("Registration number must be 4-15 letters/digits (e.g. KL11AB1234).")


def audit(db, user_id, action, entity, entity_id=None, details=""):
    db.run("INSERT INTO audit_logs (user_id, action, entity, entity_id, details, created_at) "
           "VALUES (%s,%s,%s,%s,%s,%s)", (user_id, action, entity, entity_id, details, now()))


def check_password_strength(pw):
    if len(pw or "") < 8 or not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ServiceError("Password must be at least 8 characters and contain a letter and a digit.")


# ----------------------------------------------------------------------------- users / auth
def register_user(db, full_name, email, phone, password, role="CUSTOMER", actor_id=None):
    full_name, email, phone = (full_name or "").strip(), (email or "").strip().lower(), (phone or "").strip()
    if not full_name:
        raise ServiceError("Full name is required.")
    if not EMAIL_RE.match(email):
        raise ServiceError("Enter a valid email address.")
    if phone and not re.fullmatch(r"[0-9+ ]{7,15}", phone):
        raise ServiceError("Phone number must be 7-15 digits.")
    if role not in ROLES:
        raise ServiceError("Invalid role.")
    check_password_strength(password)
    try:
        with db.transaction():
            uid = db.run("INSERT INTO users (full_name,email,phone,password_hash,role,created_at) "
                         "VALUES (%s,%s,%s,%s,%s,%s)",
                         (full_name, email, phone or None, generate_password_hash(password), role, now()))
            audit(db, actor_id or uid, "USER_CREATED", "users", uid, f"role={role}")
    except database.IntegrityError:
        raise ServiceError("An account with this email already exists.")
    return uid


MAX_FAILED_LOGINS = 5            # per email ...
LOCKOUT_MINUTES = 15             # ... within this window


def authenticate(db, email, password):
    """Return the user row, or None for bad credentials. Failed attempts are counted in audit_logs (server-side,
    so opening a new browser session does not reset the counter); too many raise ServiceError."""
    email = (email or "").strip().lower()
    recent = db.one("SELECT COUNT(*) AS n FROM audit_logs WHERE action='LOGIN_FAILED' AND details=%s AND created_at>=%s",
                    (email, now() - timedelta(minutes=LOCKOUT_MINUTES)))["n"]
    if recent >= MAX_FAILED_LOGINS:
        raise ServiceError(f"Too many failed sign-ins. Try again in {LOCKOUT_MINUTES} minutes.")
    user = db.one("SELECT * FROM users WHERE email=%s", (email,))
    if user and user["is_active"] and check_password_hash(user["password_hash"], password or ""):
        audit(db, user["user_id"], "LOGIN", "users", user["user_id"])
        return user
    audit(db, None, "LOGIN_FAILED", "users", user["user_id"] if user else None, email[:120])
    return None


def update_profile(db, user_id, full_name, phone):
    if not (full_name or "").strip():
        raise ServiceError("Full name is required.")
    phone = (phone or "").strip()
    if phone and not re.fullmatch(r"[0-9+ ]{7,15}", phone):
        raise ServiceError("Phone number must be 7-15 digits.")
    with db.transaction():
        db.run("UPDATE users SET full_name=%s, phone=%s WHERE user_id=%s", (full_name.strip(), phone or None, user_id))
        audit(db, user_id, "PROFILE_UPDATED", "users", user_id)


def change_password(db, user, current, new):
    if not check_password_hash(user["password_hash"], current or ""):
        raise ServiceError("Current password is incorrect.")
    check_password_strength(new)
    with db.transaction():
        db.run("UPDATE users SET password_hash=%s WHERE user_id=%s", (generate_password_hash(new), user["user_id"]))
        audit(db, user["user_id"], "PASSWORD_CHANGED", "users", user["user_id"])


def admin_update_user(db, actor, user_id, role, is_active):
    if role not in ROLES:
        raise ServiceError("Invalid role.")
    target = db.one("SELECT * FROM users WHERE user_id=%s", (user_id,))
    if not target:
        raise ServiceError("User not found.")
    if target["user_id"] == actor["user_id"] and (role != "ADMIN" or not is_active):
        raise ServiceError("You cannot demote or deactivate your own account.")
    with db.transaction():
        db.run("UPDATE users SET role=%s, is_active=%s WHERE user_id=%s", (role, 1 if is_active else 0, user_id))
        audit(db, actor["user_id"], "USER_UPDATED", "users", user_id, f"role={role} active={bool(is_active)}")


# ----------------------------------------------------------------------------- identity (optional)
def get_identity(db, user_id):
    row = db.one("SELECT * FROM identity_verifications WHERE user_id=%s", (user_id,))
    if row:
        row["masked"] = identity.mask(row["id_type"], row["id_last4"])
    return row


def submit_identity(db, user, id_type, number, name_on_id=""):
    """Customer provides an ID (optional). The number is format/checksum-validated, then ONLY the type and the
    last 4 characters are stored. Status starts as PENDING_REVIEW; staff confirm it against the physical card.
    Re-submitting replaces the previous entry (and resets it to PENDING_REVIEW)."""
    try:
        clean = identity.validate_format(id_type, number)
    except identity.IdentityError as e:
        raise ServiceError(str(e))
    name_on_id = (name_on_id or "").strip()[:100] or None
    status, method = "PENDING_REVIEW", "CHECKSUM"
    if identity.verify_with_provider(id_type, clean, name_on_id or user["full_name"]) is True:   # extension point
        status, method = "VERIFIED", "PROVIDER"
    with db.transaction():
        if db.one("SELECT 1 AS x FROM identity_verifications WHERE user_id=%s", (user["user_id"],)):
            db.run("UPDATE identity_verifications SET id_type=%s,id_last4=%s,name_on_id=%s,status=%s,method=%s,"
                   "reviewed_by=NULL,reviewed_at=NULL,review_note=NULL,submitted_at=%s WHERE user_id=%s",
                   (id_type, identity.last4(clean), name_on_id, status, method, now(), user["user_id"]))
        else:
            db.run("INSERT INTO identity_verifications (user_id,id_type,id_last4,name_on_id,status,method,submitted_at) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                   (user["user_id"], id_type, identity.last4(clean), name_on_id, status, method, now()))
        audit(db, user["user_id"], "ID_SUBMITTED", "identity_verifications", user["user_id"],
              f"{id_type} ****{identity.last4(clean)}")      # never the full number
    return status


def remove_identity(db, user):
    with db.transaction():
        db.run("DELETE FROM identity_verifications WHERE user_id=%s", (user["user_id"],))
        audit(db, user["user_id"], "ID_REMOVED", "identity_verifications", user["user_id"])


def review_identity(db, reviewer, user_id, approve, note=""):
    """Staff/admin confirm (or reject) a submitted ID after checking the physical document."""
    if reviewer["role"] not in ("PARKING_STAFF", "ADMIN"):
        raise ServiceError("Only staff or an administrator can review IDs.")
    if reviewer["user_id"] == user_id:
        raise ServiceError("You cannot review your own ID.")
    with db.transaction():
        row = db.one("SELECT * FROM identity_verifications WHERE user_id=%s", (user_id,), lock=True)
        if not row:
            raise ServiceError("No ID submitted for that user.")
        status = "VERIFIED" if approve else "REJECTED"
        db.run("UPDATE identity_verifications SET status=%s, method=%s, reviewed_by=%s, reviewed_at=%s, review_note=%s "
               "WHERE user_id=%s", (status, "STAFF_IN_PERSON", reviewer["user_id"], now(), (note or "").strip()[:200] or None, user_id))
        audit(db, reviewer["user_id"], f"ID_{status}", "identity_verifications", user_id)


def list_identities(db, status=None):
    sql = ("SELECT i.*, u.full_name, u.email, u.phone, r.full_name AS reviewer_name "
           "FROM identity_verifications i JOIN users u ON u.user_id=i.user_id "
           "LEFT JOIN users r ON r.user_id=i.reviewed_by WHERE 1=1")
    params = []
    if status:
        sql += " AND i.status=%s"
        params.append(status)
    rows = db.all(sql + " ORDER BY i.submitted_at DESC LIMIT 300", params)
    for r in rows:
        r["masked"] = identity.mask(r["id_type"], r["id_last4"])
    return rows


# ----------------------------------------------------------------------------- vehicles
def add_vehicle(db, actor_id, owner_id, reg, vtype, model="", colour=""):
    reg = norm_reg(reg)
    check_reg(reg)
    if vtype not in VEHICLE_TYPES:
        raise ServiceError("Choose a valid vehicle type.")
    try:
        with db.transaction():
            vid = db.run("INSERT INTO vehicles (user_id,registration_no,vehicle_type,model,colour,created_at) "
                         "VALUES (%s,%s,%s,%s,%s,%s)",
                         (owner_id, reg, vtype, (model or "").strip() or None, (colour or "").strip() or None, now()))
            audit(db, actor_id, "VEHICLE_ADDED", "vehicles", vid, reg)
    except database.IntegrityError:
        raise ServiceError("A vehicle with this registration number is already registered.")
    return vid


def deactivate_vehicle(db, actor, vehicle_id):
    v = db.one("SELECT * FROM vehicles WHERE vehicle_id=%s", (vehicle_id,))
    if not v or (actor["role"] == "CUSTOMER" and v["user_id"] != actor["user_id"]):
        raise ServiceError("Vehicle not found.")
    if db.one("SELECT 1 AS x FROM parking_sessions WHERE vehicle_id=%s AND session_status='ACTIVE'", (vehicle_id,)):
        raise ServiceError("This vehicle is currently parked.")
    if db.one("SELECT 1 AS x FROM reservations WHERE vehicle_id=%s AND status='BOOKED' AND end_time>%s",
              (vehicle_id, now())):
        raise ServiceError("Cancel the vehicle's upcoming reservations first.")
    with db.transaction():
        db.run("UPDATE vehicles SET is_active=0 WHERE vehicle_id=%s", (vehicle_id,))   # soft delete, history kept
        audit(db, actor["user_id"], "VEHICLE_DEACTIVATED", "vehicles", vehicle_id, v["registration_no"])


def list_vehicles(db, user_id=None, q=None):
    sql = ("SELECT v.*, u.full_name AS owner_name, u.phone AS owner_phone, "
           "(SELECT COUNT(*) FROM parking_sessions ps WHERE ps.vehicle_id=v.vehicle_id AND ps.session_status='ACTIVE') AS parked "
           "FROM vehicles v JOIN users u ON u.user_id=v.user_id WHERE v.is_active=1")
    params = []
    if user_id:
        sql += " AND v.user_id=%s"
        params.append(user_id)
    if q:
        sql += " AND (v.registration_no LIKE %s OR u.full_name LIKE %s)"
        params += [f"%{norm_reg(q)}%", f"%{q.strip()}%"]
    return db.all(sql + " ORDER BY v.registration_no", params)


# ----------------------------------------------------------------------------- tariff / charge
def calc_charge(tariff, entry, exit_time):
    """Fee = whole hours (rounded up) x hourly rate, capped at daily_max per 24h; free inside grace period."""
    minutes = max(0, ceil((exit_time - entry).total_seconds() / 60))
    if minutes <= tariff["grace_minutes"]:
        return D(0), minutes
    hours = ceil(minutes / 60)
    rate, cap = D(tariff["rate_per_hour"]), D(tariff["daily_max"])
    days, rem = divmod(hours, 24)
    return D(days * cap + min(rem * rate, cap)), minutes


def update_tariff(db, actor_id, tariff_id, rate, daily_max, grace):
    try:
        rate, daily_max, grace = D(rate), D(daily_max), int(grace)
    except Exception:
        raise ServiceError("Enter valid numbers.")
    if rate <= 0 or daily_max < rate or grace < 0:
        raise ServiceError("Rate must be positive, daily maximum at least the hourly rate, grace not negative.")
    with db.transaction():
        db.run("UPDATE tariffs SET rate_per_hour=%s, daily_max=%s, grace_minutes=%s, updated_at=%s WHERE tariff_id=%s",
               (rate, daily_max, grace, now(), tariff_id))
        audit(db, actor_id, "TARIFF_UPDATED", "tariffs", tariff_id, f"rate={rate} max={daily_max} grace={grace}")


# ----------------------------------------------------------------------------- slots / areas
def check_coords(lat, lon):
    """Return (lat, lon) as floats, or (None, None) when both are empty. Raises on bad values."""
    if lat in (None, "") and lon in (None, ""):
        return None, None
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        raise ServiceError("Latitude and longitude must be numbers.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ServiceError("Latitude must be between -90 and 90 and longitude between -180 and 180.")
    return round(lat, 6), round(lon, 6)


def add_area(db, actor_id, name, location, description, lat=None, lon=None):
    name = (name or "").strip()
    if not name:
        raise ServiceError("Area name is required.")
    lat, lon = check_coords(lat, lon)
    try:
        with db.transaction():
            aid = db.run("INSERT INTO parking_areas (area_name,location,description,latitude,longitude) "
                         "VALUES (%s,%s,%s,%s,%s)",
                         (name, (location or "").strip() or None, (description or "").strip() or None, lat, lon))
            audit(db, actor_id, "AREA_ADDED", "parking_areas", aid, name)
    except database.IntegrityError:
        raise ServiceError("An area with this name already exists.")
    return aid


def update_area_location(db, actor_id, area_id, lat, lon):
    lat, lon = check_coords(lat, lon)
    if not db.one("SELECT 1 AS x FROM parking_areas WHERE area_id=%s", (area_id,)):
        raise ServiceError("Parking area not found.")
    with db.transaction():
        db.run("UPDATE parking_areas SET latitude=%s, longitude=%s WHERE area_id=%s", (lat, lon, area_id))
        audit(db, actor_id, "AREA_LOCATION", "parking_areas", area_id, f"{lat},{lon}")


# ----------------------------------------------------------------------------- map data
def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in kilometres."""
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * asin(sqrt(a))


def area_map_data(db, vehicle_type=None, origin=None):
    """One dict per active area for the map / list: coordinates, free vs total slots (optionally only for
    `vehicle_type`), the hourly rate, and - when `origin=(lat, lon)` is given - the distance, nearest first.
    Free slots use the same display rule as the slot grid (slots booked to start soon do not count as free)."""
    areas = {a["area_id"]: {**a, "latitude": float(a["latitude"]) if a["latitude"] is not None else None,
                            "longitude": float(a["longitude"]) if a["longitude"] is not None else None,
                            "free": 0, "total": 0, "by_type": {}}
             for a in db.all("SELECT * FROM parking_areas WHERE is_active=1 ORDER BY area_name")}
    for s in slot_grid(db):
        a = areas.get(s["area_id"])
        if not a or s["slot_status"] == "MAINTENANCE":
            continue
        t = a["by_type"].setdefault(s["vehicle_type"], {"free": 0, "total": 0})
        t["total"] += 1
        t["free"] += s["display_status"] == "AVAILABLE"
        if vehicle_type in (None, s["vehicle_type"]):
            a["total"] += 1
            a["free"] += s["display_status"] == "AVAILABLE"
    rates = {t["vehicle_type"]: t for t in db.all("SELECT * FROM tariffs")}
    out = []
    for a in areas.values():
        a["rate"] = D(rates[vehicle_type]["rate_per_hour"]) if vehicle_type in rates else None
        a["occupancy_pct"] = round(100 * (a["total"] - a["free"]) / a["total"]) if a["total"] else 0
        a["distance_km"] = (haversine_km(origin[0], origin[1], a["latitude"], a["longitude"])
                            if origin and a["latitude"] is not None else None)
        out.append(a)
    if origin:
        out.sort(key=lambda a: (a["distance_km"] is None, a["distance_km"] or 0))
    return out


def directions_url(lat, lon):
    """Opens turn-by-turn directions to the area in Google Maps (works on phones and desktops)."""
    return f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}"


def add_slots(db, actor_id, area_id, prefix, start, count, slot_type, vehicle_type):
    prefix = (prefix or "").strip()
    try:
        start, count = int(start), int(count)
    except (TypeError, ValueError):
        raise ServiceError("Start number and count must be numbers.")
    if not prefix or len(prefix) > 10 or not 1 <= count <= 100 or start < 0:
        raise ServiceError("Give a prefix (max 10 chars) and a count between 1 and 100.")
    if slot_type not in SLOT_TYPES or vehicle_type not in VEHICLE_TYPES:
        raise ServiceError("Invalid slot or vehicle type.")
    if not db.one("SELECT 1 AS x FROM parking_areas WHERE area_id=%s", (area_id,)):
        raise ServiceError("Parking area not found.")
    try:
        with db.transaction():
            for n in range(start, start + count):
                db.run("INSERT INTO parking_slots (area_id,slot_number,slot_type,vehicle_type) VALUES (%s,%s,%s,%s)",
                       (area_id, f"{prefix}{n:02d}", slot_type, vehicle_type))
            audit(db, actor_id, "SLOTS_ADDED", "parking_slots", None,
                  f"area={area_id} {prefix}{start:02d}..+{count} {slot_type}/{vehicle_type}")
    except database.IntegrityError:
        raise ServiceError("One of those slot numbers already exists in this area.")


def set_slot_status(db, actor_id, slot_id, status):
    """Staff may flip a slot between AVAILABLE and MAINTENANCE. OCCUPIED is only ever set by vehicle entry."""
    if status not in ("AVAILABLE", "MAINTENANCE"):
        raise ServiceError("Slot status can only be set to AVAILABLE or MAINTENANCE.")
    with db.transaction():
        slot = db.one("SELECT * FROM parking_slots WHERE slot_id=%s", (slot_id,), lock=True)
        if not slot:
            raise ServiceError("Slot not found.")
        active = db.one("SELECT 1 AS x FROM parking_sessions WHERE slot_id=%s AND session_status='ACTIVE'", (slot_id,))
        if status == "AVAILABLE" and active:
            raise ServiceError("A vehicle is parked here; complete its exit first.")
        # Marking an occupied slot MAINTENANCE is allowed: exit will leave it in maintenance (business rule).
        db.run("UPDATE parking_slots SET slot_status=%s WHERE slot_id=%s", (status, slot_id))
        audit(db, actor_id, "SLOT_STATUS", "parking_slots", slot_id, f"{slot['slot_status']} -> {status}")


def set_slot_active(db, actor_id, slot_id, active):
    if not active and db.one("SELECT 1 AS x FROM parking_sessions WHERE slot_id=%s AND session_status='ACTIVE'", (slot_id,)):
        raise ServiceError("Cannot deactivate a slot with a parked vehicle.")
    with db.transaction():
        db.run("UPDATE parking_slots SET is_active=%s WHERE slot_id=%s", (1 if active else 0, slot_id))
        audit(db, actor_id, "SLOT_ACTIVE", "parking_slots", slot_id, str(bool(active)))


def slot_grid(db, area_id=None, with_vehicle=False):
    """All active slots with a display status (AVAILABLE slots booked soon show as RESERVED)."""
    n = now()
    sql = ("SELECT s.*, a.area_name FROM parking_slots s JOIN parking_areas a ON a.area_id=s.area_id "
           "WHERE s.is_active=1 AND a.is_active=1")
    params = []
    if area_id:
        sql += " AND s.area_id=%s"
        params.append(area_id)
    slots = db.all(sql + " ORDER BY a.area_name, s.slot_id", params)
    horizon = n + timedelta(minutes=RESERVATION_BUFFER_MIN)
    reserved = {r["slot_id"] for r in db.all(
        "SELECT DISTINCT slot_id FROM reservations WHERE status='BOOKED' AND start_time<%s AND end_time>%s", (horizon, n))}
    active = {}
    if with_vehicle:
        active = {r["slot_id"]: r for r in db.all(
            "SELECT ps.slot_id, ps.ticket_no, ps.entry_time, v.registration_no FROM parking_sessions ps "
            "JOIN vehicles v ON v.vehicle_id=ps.vehicle_id WHERE ps.session_status='ACTIVE'")}
    for s in slots:
        s["display_status"] = "RESERVED" if (s["slot_status"] == "AVAILABLE" and s["slot_id"] in reserved) else s["slot_status"]
        s["session"] = active.get(s["slot_id"])
    return slots


def slot_stats(slots):
    stats = {"total": len(slots), "AVAILABLE": 0, "OCCUPIED": 0, "RESERVED": 0, "MAINTENANCE": 0}
    for s in slots:
        stats[s["display_status"]] = stats.get(s["display_status"], 0) + 1
    stats["occupancy_pct"] = round(100 * stats["OCCUPIED"] / stats["total"]) if stats["total"] else 0
    return stats


# ----------------------------------------------------------------------------- vehicle entry
def _find_free_slot(db, vehicle_type, slot_type):
    n = now()
    return db.one(
        "SELECT s.* FROM parking_slots s JOIN parking_areas a ON a.area_id=s.area_id "
        "WHERE s.is_active=1 AND a.is_active=1 AND s.slot_status='AVAILABLE' AND s.slot_type=%s AND s.vehicle_type=%s "
        "AND NOT EXISTS (SELECT 1 FROM reservations r WHERE r.slot_id=s.slot_id AND r.status='BOOKED' "
        "                AND r.start_time < %s AND r.end_time > %s) "
        "ORDER BY s.slot_id LIMIT 1",
        (slot_type, vehicle_type, n + timedelta(minutes=RESERVATION_BUFFER_MIN), n))


def vehicle_entry(db, staff_id, reg, vehicle_type=None, owner_name=None, phone=None,
                  slot_type="REGULAR", slot_id=None, reservation_id=None):
    """FR-5: check the vehicle is not already parked, assign a slot, create the ticket, mark slot OCCUPIED."""
    reg = norm_reg(reg)
    check_reg(reg)
    if slot_type not in SLOT_TYPES:
        raise ServiceError("Invalid slot type.")
    try:
        with db.transaction():
            vehicle = db.one("SELECT * FROM vehicles WHERE registration_no=%s", (reg,), lock=True)
            if vehicle is None:                                   # walk-in: register vehicle + owner on the spot
                if vehicle_type not in VEHICLE_TYPES or not (owner_name or "").strip():
                    raise ServiceError("New vehicle: enter the vehicle type and owner name.")
                phone = (phone or "").strip()
                if phone and not re.fullmatch(r"[0-9+ ]{7,15}", phone):
                    raise ServiceError("Phone number must be 7-15 digits.")
                owner_id = db.run(
                    "INSERT INTO users (full_name,email,phone,password_hash,role,created_at) VALUES (%s,%s,%s,%s,'CUSTOMER',%s)",
                    (owner_name.strip(), f"walkin-{reg.lower()}@walkin.local", phone or None,
                     generate_password_hash(secrets.token_urlsafe(24)), now()))
                vid = db.run("INSERT INTO vehicles (user_id,registration_no,vehicle_type,created_at) VALUES (%s,%s,%s,%s)",
                             (owner_id, reg, vehicle_type, now()))
                vehicle = db.one("SELECT * FROM vehicles WHERE vehicle_id=%s", (vid,))
                audit(db, staff_id, "VEHICLE_ADDED", "vehicles", vid, f"{reg} (walk-in)")
            elif not vehicle["is_active"]:
                raise ServiceError("This vehicle has been deactivated.")

            if db.one("SELECT 1 AS x FROM parking_sessions WHERE vehicle_id=%s AND session_status='ACTIVE'",
                      (vehicle["vehicle_id"],), lock=True):
                raise ServiceError(f"{reg} is already parked.")

            reservation = None
            if reservation_id:
                reservation = db.one("SELECT * FROM reservations WHERE reservation_id=%s", (reservation_id,), lock=True)
                if not reservation or reservation["status"] != "BOOKED" or reservation["vehicle_id"] != vehicle["vehicle_id"]:
                    raise ServiceError("Reservation is not valid for check-in.")
                slot = db.one("SELECT * FROM parking_slots WHERE slot_id=%s", (reservation["slot_id"],), lock=True)
                if slot["slot_status"] != "AVAILABLE" or not slot["is_active"]:
                    raise ServiceError("The reserved slot is not free right now (occupied or in maintenance).")
            elif slot_id:
                slot = db.one("SELECT * FROM parking_slots WHERE slot_id=%s", (slot_id,), lock=True)
                if not slot or not slot["is_active"] or slot["slot_status"] != "AVAILABLE":
                    raise ServiceError("The chosen slot is not available.")
                if slot["vehicle_type"] != vehicle["vehicle_type"]:
                    raise ServiceError(f"That slot is for {slot['vehicle_type']} vehicles.")
                soon = db.one("SELECT 1 AS x FROM reservations WHERE slot_id=%s AND status='BOOKED' "
                              "AND start_time<%s AND end_time>%s",
                              (slot["slot_id"], now() + timedelta(minutes=RESERVATION_BUFFER_MIN), now()))
                if soon:
                    raise ServiceError("That slot is reserved for an arriving customer.")
            else:
                candidate = _find_free_slot(db, vehicle["vehicle_type"], slot_type)
                slot = db.one("SELECT * FROM parking_slots WHERE slot_id=%s", (candidate["slot_id"],), lock=True) if candidate else None
                if slot is None or slot["slot_status"] != "AVAILABLE":
                    raise ServiceError(f"No free {slot_type.lower()} slot for a {vehicle['vehicle_type'].lower()} right now.")

            tariff = db.one("SELECT tariff_id FROM tariffs WHERE vehicle_type=%s", (vehicle["vehicle_type"],))
            sid = db.run(
                "INSERT INTO parking_sessions (vehicle_id,slot_id,user_id,reservation_id,tariff_id,created_by,entry_time) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (vehicle["vehicle_id"], slot["slot_id"], vehicle["user_id"], reservation_id,
                 tariff["tariff_id"] if tariff else None, staff_id, now()))
            db.run("UPDATE parking_sessions SET ticket_no=%s WHERE session_id=%s", (f"T{sid:06d}", sid))
            db.run("UPDATE parking_slots SET slot_status='OCCUPIED' WHERE slot_id=%s", (slot["slot_id"],))
            if reservation:
                db.run("UPDATE reservations SET status='CHECKED_IN' WHERE reservation_id=%s", (reservation_id,))
            audit(db, staff_id, "VEHICLE_ENTRY", "parking_sessions", sid, f"{reg} -> slot {slot['slot_number']}")
    except database.IntegrityError:
        raise ServiceError("That slot or vehicle already has an active session.")
    return get_session(db, sid)


# ----------------------------------------------------------------------------- vehicle exit & payment
SESSION_SELECT = (
    "SELECT ps.*, v.registration_no, v.vehicle_type, u.full_name AS owner_name, u.phone AS owner_phone, "
    "s.slot_number, a.area_name, t.rate_per_hour, t.daily_max, t.grace_minutes "
    "FROM parking_sessions ps JOIN vehicles v ON v.vehicle_id=ps.vehicle_id JOIN users u ON u.user_id=ps.user_id "
    "JOIN parking_slots s ON s.slot_id=ps.slot_id JOIN parking_areas a ON a.area_id=s.area_id "
    "LEFT JOIN tariffs t ON t.tariff_id=ps.tariff_id ")


def get_session(db, session_id):
    return db.one(SESSION_SELECT + "WHERE ps.session_id=%s", (session_id,))


def _with_estimate(row, at=None):
    at = at or now()
    row["minutes"] = max(0, ceil((at - row["entry_time"]).total_seconds() / 60))
    row["est_amount"], _ = calc_charge(row, row["entry_time"], max(at, row["entry_time"]))
    return row


def active_sessions(db):
    return [_with_estimate(r) for r in db.all(SESSION_SELECT + "WHERE ps.session_status='ACTIVE' ORDER BY ps.entry_time")]


def find_active_session(db, query):
    q = (query or "").strip()
    if not q:
        raise ServiceError("Enter a ticket id or registration number.")
    row = db.one(SESSION_SELECT + "WHERE ps.session_status='ACTIVE' AND (ps.ticket_no=%s OR v.registration_no=%s)",
                 (q.upper(), norm_reg(q)))
    if not row:
        raise ServiceError("No active parking ticket found for that ticket id / registration number.")
    return _with_estimate(row)


def vehicle_exit(db, staff_id, session_id, method, reference=""):
    """FR-6/8/9/10: record exit, compute the charge, take payment, issue receipt, free the slot - one transaction."""
    if method not in PAY_METHODS:
        raise ServiceError("Choose a payment method.")
    with db.transaction():
        s = db.one("SELECT * FROM parking_sessions WHERE session_id=%s", (session_id,), lock=True)
        if not s or s["session_status"] != "ACTIVE":
            raise ServiceError("This ticket is not active (already closed?).")
        tariff = db.one("SELECT * FROM tariffs WHERE tariff_id=%s", (s["tariff_id"],))
        exit_time = max(now(), s["entry_time"])
        amount, minutes = calc_charge(tariff, s["entry_time"], exit_time)
        db.run("UPDATE parking_sessions SET exit_time=%s, total_amount=%s, session_status='COMPLETED' WHERE session_id=%s",
               (exit_time, amount, session_id))
        pid = db.run("INSERT INTO payments (session_id,amount,payment_method,payment_status,transaction_reference,transaction_date) "
                     "VALUES (%s,%s,%s,'SUCCESS',%s,%s)",
                     (session_id, amount, method, (reference or "").strip()[:100] or None, exit_time))
        db.run("INSERT INTO receipts (payment_id,receipt_number,issue_date,total_amount) VALUES (%s,%s,%s,%s)",
               (pid, f"RC{exit_time:%Y%m%d}-{pid:05d}", exit_time, amount))
        # Slot becomes available unless it was marked MAINTENANCE meanwhile.
        db.run("UPDATE parking_slots SET slot_status='AVAILABLE' WHERE slot_id=%s AND slot_status='OCCUPIED'", (s["slot_id"],))
        if s["reservation_id"]:
            db.run("UPDATE reservations SET status='COMPLETED' WHERE reservation_id=%s", (s["reservation_id"],))
        audit(db, staff_id, "VEHICLE_EXIT", "parking_sessions", session_id, f"{minutes} min, amount {amount}, {method}")
    return pid


def get_receipt(db, payment_id):
    return db.one(
        "SELECT r.*, p.amount, p.payment_method, p.payment_status, p.transaction_reference, p.transaction_date, "
        "ps.session_id, ps.ticket_no, ps.entry_time, ps.exit_time, ps.user_id, v.registration_no, v.vehicle_type, "
        "u.full_name AS owner_name, s.slot_number, a.area_name, t.rate_per_hour "
        "FROM receipts r JOIN payments p ON p.payment_id=r.payment_id "
        "JOIN parking_sessions ps ON ps.session_id=p.session_id JOIN vehicles v ON v.vehicle_id=ps.vehicle_id "
        "JOIN users u ON u.user_id=ps.user_id JOIN parking_slots s ON s.slot_id=ps.slot_id "
        "JOIN parking_areas a ON a.area_id=s.area_id LEFT JOIN tariffs t ON t.tariff_id=ps.tariff_id "
        "WHERE r.payment_id=%s", (payment_id,))


# ----------------------------------------------------------------------------- reservations
_OVERLAP = ("SELECT 1 AS x FROM reservations WHERE {col}=%s AND status IN ('BOOKED','CHECKED_IN') "
            "AND start_time < %s AND end_time > %s")


def available_slots(db, vehicle_type, start, end, area_id=None):
    sql = ("SELECT s.*, a.area_name FROM parking_slots s JOIN parking_areas a ON a.area_id=s.area_id "
           "WHERE s.is_active=1 AND a.is_active=1 AND s.slot_status<>'MAINTENANCE' AND s.vehicle_type=%s "
           "AND NOT EXISTS (SELECT 1 FROM reservations r WHERE r.slot_id=s.slot_id "
           "AND r.status IN ('BOOKED','CHECKED_IN') AND r.start_time < %s AND r.end_time > %s)")
    params = [vehicle_type, end, start]
    if area_id:
        sql += " AND s.area_id=%s"
        params.append(area_id)
    return db.all(sql + " ORDER BY a.area_name, s.slot_id", params)


def create_reservation(db, actor, vehicle_id, slot_id, start, end):
    n = now()
    if end <= start:
        raise ServiceError("End time must be after the start time.")
    if start < n - timedelta(minutes=5):
        raise ServiceError("Start time is in the past.")
    if end - start > timedelta(hours=MAX_RESERVATION_HOURS):
        raise ServiceError(f"A reservation can be at most {MAX_RESERVATION_HOURS} hours.")
    with db.transaction():
        vehicle = db.one("SELECT * FROM vehicles WHERE vehicle_id=%s AND is_active=1", (vehicle_id,))
        if not vehicle or (actor["role"] == "CUSTOMER" and vehicle["user_id"] != actor["user_id"]):
            raise ServiceError("Vehicle not found.")
        if REQUIRE_ID_FOR_RESERVATION and actor["role"] == "CUSTOMER":
            idv = get_identity(db, vehicle["user_id"])
            if not idv or idv["status"] != "VERIFIED":
                raise ServiceError("Reservations need a verified ID. Add one under Profile → Identity "
                                   "(staff will confirm it at the counter).")
        slot = db.one("SELECT * FROM parking_slots WHERE slot_id=%s", (slot_id,), lock=True)   # serialise per slot
        if not slot or not slot["is_active"] or slot["slot_status"] == "MAINTENANCE":
            raise ServiceError("That slot cannot be reserved.")
        if slot["vehicle_type"] != vehicle["vehicle_type"]:
            raise ServiceError(f"That slot is for {slot['vehicle_type']} vehicles.")
        if db.one(_OVERLAP.format(col="slot_id"), (slot_id, end, start)):
            raise ServiceError("That slot is already reserved for part of the requested period.")
        if db.one(_OVERLAP.format(col="vehicle_id"), (vehicle_id, end, start)):
            raise ServiceError("This vehicle already has a reservation in that period.")
        rid = db.run("INSERT INTO reservations (user_id,vehicle_id,slot_id,start_time,end_time,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                     (vehicle["user_id"], vehicle_id, slot_id, start, end, n))
        audit(db, actor["user_id"], "RESERVATION_CREATED", "reservations", rid, f"slot {slot['slot_number']}")
    return rid


def _change_reservation(db, actor, reservation_id, new_status, staff_only=False):
    with db.transaction():
        r = db.one("SELECT * FROM reservations WHERE reservation_id=%s", (reservation_id,), lock=True)
        if not r or (actor["role"] == "CUSTOMER" and (staff_only or r["user_id"] != actor["user_id"])):
            raise ServiceError("Reservation not found.")
        if r["status"] != "BOOKED":
            raise ServiceError(f"A {r['status'].replace('_', ' ').lower()} reservation cannot be changed.")
        if new_status == "NO_SHOW" and now() < r["start_time"]:
            raise ServiceError("The reservation has not started yet.")
        db.run("UPDATE reservations SET status=%s WHERE reservation_id=%s", (new_status, reservation_id))
        audit(db, actor["user_id"], f"RESERVATION_{new_status}", "reservations", reservation_id)


def cancel_reservation(db, actor, reservation_id):
    _change_reservation(db, actor, reservation_id, "CANCELLED")


def mark_no_show(db, actor, reservation_id):
    _change_reservation(db, actor, reservation_id, "NO_SHOW", staff_only=True)


def list_reservations(db, user_id=None, only_open=False):
    sql = ("SELECT r.*, v.registration_no, v.vehicle_type, u.full_name AS owner_name, s.slot_number, a.area_name "
           "FROM reservations r JOIN vehicles v ON v.vehicle_id=r.vehicle_id JOIN users u ON u.user_id=r.user_id "
           "JOIN parking_slots s ON s.slot_id=r.slot_id JOIN parking_areas a ON a.area_id=s.area_id WHERE 1=1")
    params = []
    if user_id:
        sql += " AND r.user_id=%s"
        params.append(user_id)
    if only_open:
        sql += " AND r.status='BOOKED'"
    return db.all(sql + " ORDER BY r.start_time DESC LIMIT 300", params)


# ----------------------------------------------------------------------------- search / history / reports
def search_sessions(db, q=None, date=None, user_id=None, limit=300):
    sql = SESSION_SELECT + "WHERE 1=1"
    params = []
    if user_id:
        sql += " AND ps.user_id=%s"
        params.append(user_id)
    if q:
        like = f"%{q.strip()}%"
        sql += " AND (v.registration_no LIKE %s OR ps.ticket_no LIKE %s OR s.slot_number LIKE %s)"
        params += [f"%{norm_reg(q)}%", like.upper(), like]
    if date:
        sql += " AND ps.entry_time >= %s AND ps.entry_time < %s"
        params += [date, date + timedelta(days=1)]
    rows = db.all(sql + f" ORDER BY ps.entry_time DESC LIMIT {int(limit)}", params)
    pay = {p["session_id"]: p for p in db.all("SELECT payment_id, session_id, payment_method FROM payments")} if rows else {}
    for r in rows:
        r["payment"] = pay.get(r["session_id"])
        if r["session_status"] == "ACTIVE":
            _with_estimate(r)
        elif r["exit_time"]:
            r["minutes"] = ceil((r["exit_time"] - r["entry_time"]).total_seconds() / 60)
    return rows


def revenue_report(db, start, end):
    """Daily and monthly revenue from SUCCESS payments with transaction_date in [start, end] (dates)."""
    rows = db.all("SELECT amount, payment_method, transaction_date FROM payments "
                  "WHERE payment_status='SUCCESS' AND transaction_date >= %s AND transaction_date < %s",
                  (datetime.combine(start, datetime.min.time()), datetime.combine(end + timedelta(days=1), datetime.min.time())))
    daily, monthly, by_method = defaultdict(lambda: [0, D(0)]), defaultdict(lambda: [0, D(0)]), defaultdict(lambda: D(0))
    for r in rows:
        amt, d = D(r["amount"]), r["transaction_date"]
        for bucket, key in ((daily, d.strftime("%Y-%m-%d")), (monthly, d.strftime("%Y-%m"))):
            bucket[key][0] += 1
            bucket[key][1] += amt
        by_method[r["payment_method"]] += amt
    daily_rows = [{"key": k, "count": v[0], "total": v[1]} for k, v in sorted(daily.items())]
    return {"daily": daily_rows,
            "monthly": [{"key": k, "count": v[0], "total": v[1]} for k, v in sorted(monthly.items())],
            "by_method": dict(by_method),
            "total": sum((r["total"] for r in daily_rows), D(0)),
            "count": len(rows),
            "max_day": max((r["total"] for r in daily_rows), default=D(0))}


def occupancy_by_area(db):
    slots = slot_grid(db)
    areas = defaultdict(list)
    for s in slots:
        areas[s["area_name"]].append(s)
    return [{"area": name, **slot_stats(items)} for name, items in areas.items()]


def revenue_today(db):
    d = now().date()
    return revenue_report(db, d, d)["total"]
