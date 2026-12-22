"""ParkSlot - Car Parking Slot Management System (Streamlit).

    streamlit run app.py

Navigation depends on the signed-in role (CUSTOMER / PARKING_STAFF / ADMIN). Every page re-checks the role,
and all rules live in services.py / the SQL schema - this file only wires pages together.
"""
import streamlit as st

import db as database
import init_db
import page_admin as admin
import page_auth as auth
import page_common as common
import page_customer as customer
import page_staff as staff
import ui
from config import as_dict

st.set_page_config(page_title="ParkSlot - Car Parking", page_icon="🅿️", layout="wide")


@st.cache_resource(show_spinner="Setting up the database...")
def _bootstrap():
    """Create tables + demo data on first start (SQLite or MySQL). Runs once per server process."""
    return init_db.ensure_database()


def _pages(role):
    P = st.Page
    home = [P(common.dashboard, title="Dashboard", icon="📊", url_path="dashboard", default=True),
            P(common.find_parking, title="Find parking (map)", icon="🗺️", url_path="map"),
            P(common.slots_page, title="Slots", icon="🚗", url_path="slots")]
    if role == "CUSTOMER":
        menu = {"Parking": home,
                "My account": [P(customer.vehicles, title="My vehicles", icon="🚙", url_path="vehicles"),
                               P(customer.reserve, title="Reserve", icon="📅", url_path="reserve"),
                               P(customer.reservations, title="Reservations", icon="🗓️", url_path="reservations"),
                               P(customer.history, title="History", icon="🧾", url_path="history"),
                               P(common.profile, title="Profile & ID", icon="👤", url_path="profile")]}
    else:
        menu = {"Parking": home,
                "Counter": [P(staff.entry, title="Entry", icon="➡️", url_path="entry"),
                            P(staff.exit_vehicle, title="Exit", icon="⬅️", url_path="exit"),
                            P(staff.parked, title="Parked now", icon="🅿️", url_path="parked"),
                            P(staff.reservations, title="Reservations", icon="🗓️", url_path="reservations"),
                            P(staff.search, title="Search", icon="🔎", url_path="search"),
                            P(staff.vehicles, title="Vehicles", icon="🚙", url_path="vehicles"),
                            P(staff.manage_slots, title="Manage slots", icon="🛠️", url_path="manage-slots"),
                            P(staff.id_review, title="ID review", icon="🪪", url_path="id-review")]}
        if role == "ADMIN":
            menu["Admin"] = [P(admin.areas, title="Parking areas", icon="📍", url_path="areas"),
                             P(admin.tariffs, title="Tariffs", icon="💰", url_path="tariffs"),
                             P(admin.users, title="Users", icon="👥", url_path="users"),
                             P(admin.reports, title="Reports", icon="📈", url_path="reports"),
                             P(admin.audit_log, title="Audit log", icon="📜", url_path="audit")]
        menu["My account"] = [P(common.profile, title="Profile", icon="👤", url_path="profile")]
    return menu


def main():
    ui.inject_css()
    try:
        _bootstrap()
        conn = database.connect(as_dict())
    except Exception as exc:                                    # bad MySQL password, server down, ...
        st.error(f"Could not connect to the database: {exc}")
        st.caption("Check DB_BACKEND / DB_HOST / DB_USER / DB_PASSWORD (see README). "
                   "Set DB_BACKEND=sqlite to run without MySQL.")
        st.stop()
    st.session_state["_db"] = conn
    try:
        # Re-read the user on every run so deactivation / role changes take effect immediately.
        user = None
        uid = st.session_state.get("_uid")
        if uid:
            user = conn.one("SELECT * FROM users WHERE user_id=%s AND is_active=1", (uid,))
            if not user:
                st.session_state.pop("_uid", None)
        st.session_state["_user"] = user

        if not user:
            st.navigation([st.Page(auth.login_page, title="Sign in", icon="🔐")], position="hidden").run()
            return

        with st.sidebar:
            st.markdown(f"### 🅿️ ParkSlot\n**{user['full_name']}**  \n{ui.pill(user['role'])}", unsafe_allow_html=True)
            if st.button("Sign out", key="signout"):
                for k in [k for k in st.session_state if k != "_db"]:
                    del st.session_state[k]
                ui.flash("Signed out.", "info")
                st.rerun()
        st.navigation(_pages(user["role"]), expanded=True).run()
    finally:
        conn.close()


main()
