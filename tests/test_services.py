"""Business-rule tests on the service layer + SQL constraints (SQLite backend; same SQL as MySQL).
Run:  python -m pytest -q"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

import db as database
import identity
import services
from conftest import CUST

STAFF_ID, CUST_ID, ADMIN_ID = 2, 3, 1
CUSTOMER = {"user_id": CUST_ID, "role": "CUSTOMER", "full_name": "Demo Customer"}
STAFF = {"user_id": STAFF_ID, "role": "PARKING_STAFF"}
ADMIN = {"user_id": ADMIN_ID, "role": "ADMIN"}


def enter(db, reg, vtype="CAR", **kw):
    return services.vehicle_entry(db, STAFF_ID, reg, vtype, kw.pop("owner", "Walk In"), kw.pop("phone", ""), **kw)


# ----------------------------------------------------------------------------- charges / entry / exit
def test_charge_rules():
    t = {"rate_per_hour": 40, "daily_max": 300, "grace_minutes": 10}
    e = datetime(2026, 1, 1, 8, 0)
    assert services.calc_charge(t, e, e + timedelta(minutes=10))[0] == 0            # grace
    assert services.calc_charge(t, e, e + timedelta(minutes=11))[0] == 40           # 1 started hour
    assert services.calc_charge(t, e, e + timedelta(hours=1, minutes=1))[0] == 80
    assert services.calc_charge(t, e, e + timedelta(hours=12))[0] == 300            # daily cap
    assert services.calc_charge(t, e, e + timedelta(hours=26))[0] == 380            # 300 + 2h


def test_walkin_entry_exit_payment_receipt(dbc):
    s = enter(dbc, "kl 07 xy 1111", phone="9876543210")
    assert s["ticket_no"] == "T000001" and s["slot_number"] == "G-01"             # first free CAR/REGULAR slot
    assert dbc.one("SELECT slot_status FROM parking_slots WHERE slot_number='G-01'")["slot_status"] == "OCCUPIED"
    with pytest.raises(services.ServiceError, match="already parked"):
        enter(dbc, "KL07XY1111")
    dbc.run("UPDATE parking_sessions SET entry_time=%s WHERE session_id=1", (services.now() - timedelta(hours=2, minutes=30),))
    assert services.find_active_session(dbc, "T000001")["est_amount"] == Decimal("120.00")   # 3 h x 40
    pid = services.vehicle_exit(dbc, STAFF_ID, 1, "UPI", "UPI123")
    r = services.get_receipt(dbc, pid)
    assert Decimal(str(r["amount"])) == Decimal("120") and r["receipt_number"].startswith("RC")
    assert dbc.one("SELECT slot_status FROM parking_slots WHERE slot_number='G-01'")["slot_status"] == "AVAILABLE"
    with pytest.raises(services.ServiceError, match="not active"):
        services.vehicle_exit(dbc, STAFF_ID, 1, "CASH")
    assert dbc.one("SELECT COUNT(*) AS n FROM payments")["n"] == 1
    assert dbc.one("SELECT COUNT(*) AS n FROM audit_logs WHERE action='VEHICLE_EXIT'")["n"] == 1


def test_no_slot_left_and_type_matching(dbc):
    for i in range(2):                                                              # only 2 VAN slots exist
        enter(dbc, f"VAN000{i}", "VAN")
    with pytest.raises(services.ServiceError, match="No free regular slot"):
        enter(dbc, "VAN0009", "VAN")
    car_slot = dbc.one("SELECT slot_id FROM parking_slots WHERE vehicle_type='CAR' LIMIT 1")["slot_id"]
    with pytest.raises(services.ServiceError, match="is for CAR"):
        enter(dbc, "BIKE1234", "BIKE", slot_id=car_slot)


def test_database_blocks_double_active_session(dbc):
    veh = dbc.one("SELECT * FROM vehicles LIMIT 1")
    other = dbc.run("INSERT INTO vehicles (user_id,registration_no,vehicle_type) VALUES (%s,'OTHER0001','CAR')", (veh["user_id"],))
    ins = "INSERT INTO parking_sessions (vehicle_id,slot_id,user_id,entry_time) VALUES (%s,1,%s,%s)"
    dbc.run(ins, (veh["vehicle_id"], veh["user_id"], services.now()))
    with pytest.raises(database.IntegrityError):
        dbc.run(ins, (other, veh["user_id"], services.now()))                      # same slot, second ACTIVE session


def test_maintenance_survives_exit(dbc):
    enter(dbc, "MAINT001")
    services.set_slot_status(dbc, STAFF_ID, 1, "MAINTENANCE")
    services.vehicle_exit(dbc, STAFF_ID, 1, "CASH")
    assert dbc.one("SELECT slot_status FROM parking_slots WHERE slot_id=1")["slot_status"] == "MAINTENANCE"


# ----------------------------------------------------------------------------- reservations
def test_reservation_overlap_checkin_and_cancel(dbc):
    start = (services.now() + timedelta(hours=2)).replace(second=0)
    end = start + timedelta(hours=2)
    car = dbc.one("SELECT vehicle_id FROM vehicles WHERE registration_no='KL11AB1234'")["vehicle_id"]
    assert "G-01" in [s["slot_number"] for s in services.available_slots(dbc, "CAR", start, end)]
    r1 = services.create_reservation(dbc, CUSTOMER, car, 1, start, end)
    other = services.add_vehicle(dbc, CUST_ID, CUST_ID, "KL01ZZ0001", "CAR")
    with pytest.raises(services.ServiceError, match="already reserved"):
        services.create_reservation(dbc, CUSTOMER, other, 1, start + timedelta(hours=1), end + timedelta(hours=1))
    with pytest.raises(services.ServiceError, match="already has a reservation"):
        services.create_reservation(dbc, CUSTOMER, car, 2, start, end)
    r2 = services.create_reservation(dbc, CUSTOMER, other, 1, end, end + timedelta(hours=1))   # adjacent is fine
    eve = services.register_user(dbc, "Eve", "eve@x.com", "", "Passw0rdX")
    with pytest.raises(services.ServiceError, match="not found"):                  # another customer cannot cancel it
        services.cancel_reservation(dbc, {"user_id": eve, "role": "CUSTOMER"}, r1)
    s = services.vehicle_entry(dbc, STAFF_ID, "KL11AB1234", reservation_id=r1)    # staff check-in uses the reserved slot
    assert s["slot_number"] == "G-01"
    assert dbc.one("SELECT status FROM reservations WHERE reservation_id=%s", (r1,))["status"] == "CHECKED_IN"
    services.cancel_reservation(dbc, CUSTOMER, r2)
    services.vehicle_exit(dbc, STAFF_ID, s["session_id"], "CASH")
    assert dbc.one("SELECT status FROM reservations WHERE reservation_id=%s", (r1,))["status"] == "COMPLETED"


def test_walkin_avoids_slot_reserved_soon(dbc):
    start = services.now() + timedelta(minutes=20)
    services.create_reservation(dbc, CUSTOMER, 1, 1, start, start + timedelta(hours=1))
    assert enter(dbc, "WALK0001")["slot_number"] == "G-02"


# ----------------------------------------------------------------------------- users / reports / privacy
def test_registration_and_duplicates(dbc):
    services.register_user(dbc, "New User", "new@x.com", "", "abcd1234")
    with pytest.raises(services.ServiceError, match="already exists"):
        services.register_user(dbc, "N", "new@x.com", "", "abcd1234")
    with pytest.raises(services.ServiceError, match="at least 8"):
        services.register_user(dbc, "N", "n2@x.com", "", "short")
    with pytest.raises(services.ServiceError, match="already registered"):
        services.add_vehicle(dbc, CUST_ID, CUST_ID, "kl-11-ab-1234", "CAR")


def test_admin_reports_and_tariff(dbc):
    enter(dbc, "REV00001")
    dbc.run("UPDATE parking_sessions SET entry_time=%s", (services.now() - timedelta(hours=1, minutes=5),))
    services.vehicle_exit(dbc, STAFF_ID, 1, "CARD")
    today = services.now().date()
    assert services.revenue_report(dbc, today, today)["total"] == Decimal("80.00")
    services.update_tariff(dbc, ADMIN_ID, 1, "50", "400", "5")
    assert float(dbc.one("SELECT rate_per_hour FROM tariffs WHERE tariff_id=1")["rate_per_hour"]) == 50
    with pytest.raises(services.ServiceError, match="own account"):
        services.admin_update_user(dbc, ADMIN, 1, "CUSTOMER", True)


def test_customer_history_is_scoped(dbc):
    enter(dbc, "PRIV0001", owner="Someone Else")
    services.vehicle_exit(dbc, STAFF_ID, 1, "CASH")
    assert services.search_sessions(dbc, user_id=CUST_ID) == []
    assert len(services.search_sessions(dbc, q="PRIV")) == 1


def test_login_lockout_after_repeated_failures(dbc):
    for _ in range(services.MAX_FAILED_LOGINS):
        assert services.authenticate(dbc, CUST, "wrong-pass") is None
    with pytest.raises(services.ServiceError, match="Too many"):
        services.authenticate(dbc, CUST, "Customer@123")                           # even the right password is refused
    assert services.authenticate(dbc, "admin@parking.local", "Admin@123")         # other accounts unaffected


# ----------------------------------------------------------------------------- map
def test_area_map_data_distance_and_availability(dbc):
    origin = (11.2494, 75.7804)                                                    # exactly at Mananchira Lot
    areas = services.area_map_data(dbc, "CAR", origin)
    assert [a["area_name"] for a in areas] == ["Mananchira Lot", "Railway Station Lot", "Beach Road Lot"]
    assert areas[0]["distance_km"] < 0.01 and areas[1]["distance_km"] < areas[2]["distance_km"]
    mana = areas[0]
    assert (mana["free"], mana["total"]) == (12, 12)                              # CAR slots only (8+2+2)
    by_name = lambda vt: {a["area_name"]: a for a in services.area_map_data(dbc, vt)}      # noqa: E731
    assert by_name("VAN")["Mananchira Lot"]["total"] == 2 and by_name("VAN")["Beach Road Lot"]["total"] == 0
    enter(dbc, "MAP00001")                                                         # one car parks in G-01 -> 11 free
    cars = by_name("CAR")
    assert (cars["Mananchira Lot"]["free"], cars["Mananchira Lot"]["total"]) == (11, 12)
    assert cars["Mananchira Lot"]["occupancy_pct"] == 8 and cars["Beach Road Lot"]["free"] == 8
    assert cars["Mananchira Lot"]["rate"] == Decimal("40.00")
    services.set_slot_status(dbc, STAFF_ID, 2, "MAINTENANCE")                      # maintenance slots leave the count
    assert by_name("CAR")["Mananchira Lot"]["total"] == 11


def test_haversine_known_distance():
    assert abs(services.haversine_km(0, 0, 1, 0) - 111.19) < 0.05                  # 1 degree of latitude
    assert abs(services.haversine_km(10, 20, 10, 20)) < 1e-9
    # Kozhikode -> Kochi straight line: ~147.6 km north-south, ~53 km east-west -> ~157 km (road distance is longer)
    assert 155 < services.haversine_km(11.2588, 75.7804, 9.9312, 76.2673) < 159


def test_area_coordinates_validation_and_update(dbc):
    aid = services.add_area(dbc, ADMIN_ID, "New Lot", "Somewhere", "", "11.3", "75.8")
    row = dbc.one("SELECT latitude, longitude FROM parking_areas WHERE area_id=%s", (aid,))
    assert float(row["latitude"]) == 11.3 and float(row["longitude"]) == 75.8
    for bad in (("95", "75"), ("11", "200"), ("abc", "75")):
        with pytest.raises(services.ServiceError):
            services.add_area(dbc, ADMIN_ID, f"Bad{bad}", "", "", *bad)
    services.update_area_location(dbc, ADMIN_ID, aid, 12.5, 76.1)
    assert float(dbc.one("SELECT latitude FROM parking_areas WHERE area_id=%s", (aid,))["latitude"]) == 12.5
    no_coords = services.add_area(dbc, ADMIN_ID, "No coords", "", "")              # optional
    assert dbc.one("SELECT latitude FROM parking_areas WHERE area_id=%s", (no_coords,))["latitude"] is None
    areas = services.area_map_data(dbc, "CAR", (11.25, 75.78))
    assert areas[-1]["distance_km"] is None                                        # un-located areas sort last, no crash


# ----------------------------------------------------------------------------- optional identity verification
AADHAAR_BASE = "23456789012"
AADHAAR = AADHAAR_BASE + identity.verhoeff_check_digit(AADHAAR_BASE)              # a checksum-valid test number


def test_aadhaar_format_and_checksum():
    assert identity.validate_format("AADHAAR", AADHAAR[:4] + " " + AADHAAR[4:8] + "-" + AADHAAR[8:]) == AADHAAR
    wrong = AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10)
    for bad in (wrong, "12345678901", "023456789012", "abcd", ""):
        with pytest.raises(identity.IdentityError):
            identity.validate_format("AADHAAR", bad)
    assert identity.validate_format("PAN", "abcpe1234f") == "ABCPE1234F"
    with pytest.raises(identity.IdentityError):
        identity.validate_format("PAN", "ABCDE1234F")
    assert identity.mask("AADHAAR", "9012").startswith("XXXX XXXX")


def test_identity_stores_only_last4_and_review_flow(dbc):
    assert services.get_identity(dbc, CUST_ID) is None                             # optional: nothing by default
    assert services.submit_identity(dbc, CUSTOMER, "AADHAAR", AADHAAR, "Demo Customer") == "PENDING_REVIEW"
    # the full number must not be anywhere in the database
    everything = " ".join(str(v) for t in ("identity_verifications", "audit_logs", "users")
                          for row in dbc.all(f"SELECT * FROM {t}") for v in row.values())
    assert AADHAAR not in everything and AADHAAR[:8] not in everything
    idv = services.get_identity(dbc, CUST_ID)
    assert idv["id_last4"] == AADHAAR[-4:] and idv["masked"] == f"XXXX XXXX {AADHAAR[-4:]}"
    with pytest.raises(services.ServiceError, match="Only staff"):
        services.review_identity(dbc, CUSTOMER, CUST_ID, True)
    with pytest.raises(services.ServiceError, match="own ID"):
        services.review_identity(dbc, {"user_id": CUST_ID, "role": "ADMIN"}, CUST_ID, True)
    services.review_identity(dbc, STAFF, CUST_ID, True, "Checked original card")
    idv = services.get_identity(dbc, CUST_ID)
    assert idv["status"] == "VERIFIED" and idv["reviewed_by"] == STAFF_ID and idv["method"] == "STAFF_IN_PERSON"
    services.submit_identity(dbc, CUSTOMER, "AADHAAR", AADHAAR)                    # re-submitting resets to pending
    assert services.get_identity(dbc, CUST_ID)["status"] == "PENDING_REVIEW"
    services.review_identity(dbc, ADMIN, CUST_ID, False, "Blurry")
    assert services.list_identities(dbc, "REJECTED")[0]["review_note"] == "Blurry"
    services.remove_identity(dbc, CUSTOMER)
    assert services.get_identity(dbc, CUST_ID) is None
    with pytest.raises(services.ServiceError, match="checksum"):
        services.submit_identity(dbc, CUSTOMER, "AADHAAR", "234567890125")


def test_id_is_optional_unless_operator_requires_it(dbc, monkeypatch):
    start = services.now() + timedelta(hours=3)
    car = 1
    services.create_reservation(dbc, CUSTOMER, car, 1, start, start + timedelta(hours=1))   # works with no ID at all
    monkeypatch.setattr(services, "REQUIRE_ID_FOR_RESERVATION", True)
    with pytest.raises(services.ServiceError, match="verified ID"):
        services.create_reservation(dbc, CUSTOMER, car, 2, start, start + timedelta(hours=1))
    services.submit_identity(dbc, CUSTOMER, "AADHAAR", AADHAAR)
    with pytest.raises(services.ServiceError, match="verified ID"):                # pending is not enough
        services.create_reservation(dbc, CUSTOMER, car, 2, start + timedelta(hours=5), start + timedelta(hours=6))
    services.review_identity(dbc, STAFF, CUST_ID, True)
    services.create_reservation(dbc, CUSTOMER, car, 2, start + timedelta(hours=5), start + timedelta(hours=6))
