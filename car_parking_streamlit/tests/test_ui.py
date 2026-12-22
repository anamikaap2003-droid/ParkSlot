"""Streamlit UI tests (AppTest): every page renders for its role, role checks hold, and key forms work end-to-end."""
import pytest
from streamlit.testing.v1 import AppTest

import services
from conftest import ADMIN, CUST, ROOT, STAFF, rerun, run_page
from test_services import AADHAAR

PAGES = {
    CUST: "page_common.dashboard page_common.find_parking page_common.slots_page page_customer.vehicles "
          "page_customer.reserve page_customer.reservations page_customer.history page_common.profile",
    STAFF: "page_common.dashboard page_common.find_parking page_staff.entry page_staff.exit_vehicle page_staff.parked "
           "page_staff.reservations page_staff.search page_staff.vehicles page_staff.manage_slots page_staff.id_review",
    ADMIN: "page_admin.areas page_admin.tariffs page_admin.users page_admin.reports page_admin.audit_log "
           "page_staff.entry page_staff.id_review page_common.profile",
}
CASES = [(email, p) for email, pages in PAGES.items() for p in pages.split()]


@pytest.mark.parametrize("email,page", CASES, ids=[f"{e.split('@')[0]}-{p}" for e, p in CASES])
def test_page_renders(dbc, email, page):
    at = run_page(page, email)
    assert not at.exception, [e.value for e in at.exception]


@pytest.mark.parametrize("email,page", [
    (CUST, "page_staff.entry"), (CUST, "page_staff.id_review"), (CUST, "page_admin.users"), (CUST, "page_admin.reports"),
    (STAFF, "page_admin.users"), (STAFF, "page_admin.areas"), (STAFF, "page_customer.vehicles"),
    (ADMIN, "page_customer.reserve")])
def test_wrong_role_is_blocked(dbc, email, page):
    at = run_page(page, email)
    assert not at.exception
    assert any("do not have permission" in e.value for e in at.error)


def _full_app(dbc):
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()


def test_login_wrong_and_right_password(dbc):
    at = _full_app(dbc)
    at.text_input[0].set_value(CUST)
    at.text_input[1].set_value("nope")
    at.button[0].click().run()
    assert any("Invalid email or password" in e.value for e in at.error)
    at.text_input[1].set_value("Customer@123")
    at.button[0].click().run()
    assert not at.exception and at.session_state["_uid"] == 3
    assert any("Demo Customer" in m.value for m in at.sidebar.markdown)            # signed in, sidebar shows the user


def test_register_with_optional_id(dbc):
    at = _full_app(dbc)
    r = {t.label: t for t in at.text_input}
    at.text_input(key="reg_email").set_value("new.user@example.com")
    at.text_input(key="reg_pw").set_value("abcd1234")
    [t for t in at.text_input if t.label == "Full name"][0].set_value("New User")
    [t for t in at.text_input if t.label == "Confirm password"][0].set_value("abcd1234")
    at.text_input(key="reg_id_number").set_value(AADHAAR)
    [b for b in at.button if b.label == "Create account"][0].click().run()
    assert not at.exception
    u = dbc.one("SELECT user_id FROM users WHERE email='new.user@example.com'")
    assert u, "account created"
    idv = services.get_identity(dbc, u["user_id"])
    assert idv and idv["id_last4"] == AADHAAR[-4:] and idv["status"] == "PENDING_REVIEW"


def test_register_without_id_is_fine(dbc):
    at = _full_app(dbc)
    at.text_input(key="reg_email").set_value("plain@example.com")
    at.text_input(key="reg_pw").set_value("abcd1234")
    [t for t in at.text_input if t.label == "Full name"][0].set_value("Plain User")
    [t for t in at.text_input if t.label == "Confirm password"][0].set_value("abcd1234")
    [b for b in at.button if b.label == "Create account"][0].click().run()
    assert dbc.one("SELECT user_id FROM users WHERE email='plain@example.com'")
    assert dbc.one("SELECT COUNT(*) AS n FROM identity_verifications")["n"] == 0


def test_staff_entry_form_issues_ticket(dbc):
    at = run_page("page_staff.entry", STAFF)
    at.text_input(key="e_reg_0").set_value("KL07XY1111")
    at.text_input(key="e_ow_0").set_value("Walk In")
    [b for b in at.button if b.label == "Issue ticket"][0].click()
    rerun(at, "page_staff.entry", STAFF)
    assert not at.exception
    assert dbc.one("SELECT ticket_no FROM parking_sessions")["ticket_no"] == "T000001"
    assert any("Ticket T000001 issued" in s.value for s in at.success)


def test_staff_entry_form_shows_rule_errors(dbc):
    at = run_page("page_staff.entry", STAFF)
    at.text_input(key="e_reg_0").set_value("ab")                                    # too short
    [b for b in at.button if b.label == "Issue ticket"][0].click()
    rerun(at, "page_staff.entry", STAFF)
    assert any("Registration number must be" in e.value for e in at.error)
    assert dbc.one("SELECT COUNT(*) AS n FROM parking_sessions")["n"] == 0


def test_customer_profile_identity_submit(dbc):
    at = run_page("page_common.profile", CUST)
    at.text_input(key="prof_id_number").set_value(AADHAAR)
    [b for b in at.button if b.label == "Submit ID"][0].click()
    rerun(at, "page_common.profile", CUST)
    assert not at.exception
    idv = services.get_identity(dbc, 3)
    assert idv and idv["id_last4"] == AADHAAR[-4:]
    # a mistyped Aadhaar is refused with a clear message and nothing is stored
    services.remove_identity(dbc, {"user_id": 3})
    at = run_page("page_common.profile", CUST)
    at.text_input(key="prof_id_number").set_value("234567890125")
    [b for b in at.button if b.label == "Submit ID"][0].click()
    rerun(at, "page_common.profile", CUST)
    assert any("checksum" in e.value for e in at.error) and services.get_identity(dbc, 3) is None


def test_staff_id_review_approves(dbc):
    services.submit_identity(dbc, {"user_id": 3, "full_name": "Demo Customer"}, "AADHAAR", AADHAAR, "Demo Customer")
    at = run_page("page_staff.id_review", STAFF)
    assert not at.exception
    at.button(key="ida3").click()
    rerun(at, "page_staff.id_review", STAFF)
    assert services.get_identity(dbc, 3)["status"] == "VERIFIED"


def test_admin_can_place_area_on_map_via_coordinates(dbc):
    at = run_page("page_admin.areas", ADMIN, ar_pick=(11.30, 75.85))
    assert not at.exception
    [t for t in at.text_input if t.label == "Area name"][0].set_value("Picked Lot")
    [b for b in at.button if b.label == "Add area"][0].click()
    rerun(at, "page_admin.areas", ADMIN)
    row = dbc.one("SELECT latitude, longitude FROM parking_areas WHERE area_name='Picked Lot'")
    assert row and float(row["latitude"]) == 11.3 and float(row["longitude"]) == 75.85


def test_find_parking_with_origin_lists_nearest_first(dbc):
    at = run_page("page_common.find_parking", CUST, fp_origin=(11.2434, 75.7838))   # at the Railway Station Lot
    assert not at.exception
    names = [m.value for m in at.markdown if "Lot" in m.value and "**" in m.value]
    assert names[0].startswith("**Railway Station Lot**")
