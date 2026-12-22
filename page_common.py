"""Pages for every signed-in role: dashboard, slot grid, map / find parking, profile."""
import streamlit as st

import identity
import maps_ui
import services
import ui
from page_auth import _id_fields

ALL = ("CUSTOMER", "PARKING_STAFF", "ADMIN")


# ----------------------------------------------------------------------------- dashboard
def dashboard():
    u = ui.require(*ALL)
    ui.header(f"Welcome, {u['full_name'].split()[0]}", "Live view of every parking slot.")
    is_staff = u["role"] in ui.STAFF
    slots = services.slot_grid(ui.db(), with_vehicle=is_staff)
    ui.stats_row(services.slot_stats(slots))
    if is_staff:
        c = st.columns(3)
        c[0].metric("Revenue today", ui.money(services.revenue_today(ui.db())))
        c[1].metric("Parked now", len(services.active_sessions(ui.db())))
        c[2].metric("Open reservations", len(services.list_reservations(ui.db(), only_open=True)))
    st.subheader("Slots")
    ui.legend()
    ui.slot_grid(slots, show_vehicle=is_staff)


# ----------------------------------------------------------------------------- slots
def slots_page():
    u = ui.require(*ALL)
    ui.header("Slots", "Availability by area. A slot booked to start within the hour shows as reserved.")
    areas = ui.db().all("SELECT * FROM parking_areas WHERE is_active=1 ORDER BY area_name")
    choice = st.selectbox("Area", [None] + areas, format_func=lambda a: "All areas" if a is None else a["area_name"])
    grid = services.slot_grid(ui.db(), area_id=choice["area_id"] if choice else None, with_vehicle=u["role"] in ui.STAFF)
    ui.stats_row(services.slot_stats(grid))
    ui.legend()
    ui.slot_grid(grid, show_vehicle=u["role"] in ui.STAFF)


# ----------------------------------------------------------------------------- map
def find_parking():
    u = ui.require(*ALL)
    ui.header("Find parking", "See every car park on the map, how many slots are free, and which one is nearest.")
    vtypes = list(services.VEHICLE_TYPES)
    if "fp_vt" not in st.session_state:
        mine = services.list_vehicles(ui.db(), u["user_id"]) if u["role"] == "CUSTOMER" else []
        st.session_state["fp_vt"] = mine[0]["vehicle_type"] if mine else "CAR"
    vt = st.segmented_control("Vehicle type", vtypes, key="fp_vt", format_func=ui.label, selection_mode="single") or "CAR"

    origin = st.session_state.get("fp_origin")
    areas = services.area_map_data(ui.db(), vt, origin)
    left, right = st.columns([3, 2], gap="medium")

    with left:
        maps_ui.legend()
        click = maps_ui.availability_map(
            areas, origin=origin, vehicle_type=vt, key="fp_map",
            pick_label="Click the map to set your location - the list then sorts by distance.")
        if click and click != st.session_state.get("_fp_click_seen"):
            st.session_state["_fp_click_seen"] = click
            st.session_state["fp_origin"] = click
            st.rerun()
        with st.expander("Or type your coordinates"):
            c1, c2, c3 = st.columns([2, 2, 1], vertical_alignment="bottom")
            lat = c1.number_input("Latitude", value=origin[0] if origin else None, format="%.6f", key="fp_lat")
            lon = c2.number_input("Longitude", value=origin[1] if origin else None, format="%.6f", key="fp_lon")
            if c3.button("Set", key="fp_set"):
                try:
                    st.session_state["fp_origin"] = services.check_coords(lat, lon)
                    if st.session_state["fp_origin"] == (None, None):
                        st.session_state["fp_origin"] = None
                    st.rerun()
                except services.ServiceError as exc:
                    st.error(str(exc))
        if origin and st.button("Clear my location"):
            st.session_state["fp_origin"] = None
            st.rerun()

    with right:
        st.subheader("Nearest first" if origin else "Parking areas")
        if not areas:
            st.info("No parking areas yet.")
        for a in areas:
            with st.container(border=True):
                st.markdown(f"**{a['area_name']}**  \n<span style='opacity:.7;font-size:13px'>{a['location'] or ''}</span>",
                            unsafe_allow_html=True)
                c = st.columns(3)
                for col, cap, val in zip(c, (f"Free ({ui.label(vt)})", "Rate / hour", "Distance"),
                                         (f"{a['free']} / {a['total']}", ui.money(a["rate"]) if a["rate"] else "—",
                                          f"{a['distance_km']:.1f} km" if a["distance_km"] is not None else "—")):
                    col.caption(cap)
                    col.markdown(f"<div style='font-size:1.25rem;font-weight:600;white-space:nowrap'>{val}</div>",
                                 unsafe_allow_html=True)
                st.progress(a["occupancy_pct"] / 100, text=f"{a['occupancy_pct']}% full")
                if a["latitude"] is not None:
                    st.link_button("Get directions ↗", services.directions_url(a["latitude"], a["longitude"]))
                else:
                    st.caption("No map position set yet (an admin can add one).")
        if u["role"] == "CUSTOMER":
            st.caption("Ready to book? Open **Reserve** in the sidebar.")


# ----------------------------------------------------------------------------- profile
def profile():
    u = ui.require(*ALL)
    ui.header("Profile", f"{u['email']} · {ui.label(u['role'])}")
    tabs = st.tabs(["Details", "Password"] + (["Identity (optional)"] if u["role"] == "CUSTOMER" else []))

    with tabs[0]:
        with st.form("profile"):
            name = st.text_input("Full name", u["full_name"], max_chars=100)
            phone = st.text_input("Phone", u["phone"] or "", max_chars=15)
            if st.form_submit_button("Save", type="primary"):
                ui.attempt(services.update_profile, ui.db(), u["user_id"], name, phone, ok="Profile updated.")

    with tabs[1]:
        with st.form("password"):
            cur = st.text_input("Current password", type="password")
            new = st.text_input("New password", type="password")
            conf = st.text_input("Confirm new password", type="password")
            if st.form_submit_button("Change password", type="primary"):
                if new != conf:
                    st.error("New passwords do not match.")
                else:
                    ui.attempt(services.change_password, ui.db(), u, cur, new, ok="Password changed.")

    if u["role"] == "CUSTOMER":
        with tabs[2]:
            identity_section(u)


def identity_section(u):
    """Optional ID (Aadhaar etc.). Nothing in the app needs it unless the operator switches that rule on."""
    st.caption("Completely optional. We check the number is well formed (for Aadhaar: 12 digits + checksum) and keep "
               "**only the ID type and its last 4 characters** - never the full number. Staff then confirm it against "
               "your physical card at the counter; that confirmation is what marks it *Verified*.")
    if services.REQUIRE_ID_FOR_RESERVATION:
        st.warning("This parking operator requires a verified ID before you can reserve a slot.")
    cur = services.get_identity(ui.db(), u["user_id"])
    if cur:
        st.markdown(f"**Status:** {ui.pill(cur['status'])} &nbsp; {identity.ID_TYPES[cur['id_type']]} "
                    f"<span class='mono'>{cur['masked']}</span>", unsafe_allow_html=True)
        if cur["status"] == "PENDING_REVIEW":
            st.info("Waiting for staff to confirm it - show your original ID at the parking counter.")
        elif cur["status"] == "VERIFIED":
            st.success(f"Verified on {ui.dt(cur['reviewed_at'])}.")
        elif cur["status"] == "REJECTED":
            st.error(f"Not accepted{': ' + cur['review_note'] if cur['review_note'] else ''}. You can submit it again below.")
        if st.button("Remove my ID", key="id_remove"):
            ui.attempt(services.remove_identity, ui.db(), u, ok="ID removed.")
    with st.form("identity"):
        st.markdown("**Replace your ID**" if cur else "**Add an ID**")
        id_type, number, name = _id_fields("prof_id")
        if st.form_submit_button("Submit ID", type="primary"):
            if not number.strip():
                st.error("Enter the ID number.")
            else:
                ui.attempt(services.submit_identity, ui.db(), u, id_type, number, name,
                           ok="ID submitted. Staff will confirm it at the counter.")
