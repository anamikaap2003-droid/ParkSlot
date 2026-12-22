"""Administrator pages: parking areas (with map placement), tariffs, users, reports, audit log."""
from datetime import timedelta

import pandas as pd
import streamlit as st

import maps_ui
import services
import ui


# ----------------------------------------------------------------------------- areas + map placement
def areas():
    u = ui.require("ADMIN")
    ui.header("Parking areas", "Add car parks, place them on the map, and create their slots.")
    pick = st.session_state.get("ar_pick")
    data = services.area_map_data(ui.db())
    maps_ui.legend()
    click = maps_ui.availability_map(data, marker_at=pick, height=380, key="ar_map",
                                     pick_label="Click the map to choose a location, then use it in the tabs below.")
    if click and click != st.session_state.get("_ar_click_seen"):
        st.session_state["_ar_click_seen"] = click
        st.session_state["ar_pick"] = click
        st.rerun()
    if pick:
        c = st.columns([4, 1], vertical_alignment="center")
        c[0].success(f"Selected point: {pick[0]:.6f}, {pick[1]:.6f}")
        if c[1].button("Clear point"):
            st.session_state["ar_pick"] = None
            st.rerun()

    rows = ui.db().all("SELECT a.*, (SELECT COUNT(*) FROM parking_slots s WHERE s.area_id=a.area_id AND s.is_active=1) AS slots "
                       "FROM parking_areas a ORDER BY a.area_name")
    t_add, t_loc, t_slots = st.tabs(["Add area", "Set / move location", "Add slots"])

    with t_add:
        with st.form("add_area", clear_on_submit=True):
            name = st.text_input("Area name", max_chars=100)
            c = st.columns(2)
            loc = c[0].text_input("Location / address", max_chars=150)
            desc = c[1].text_input("Description", max_chars=200)
            c = st.columns(2)
            lat = c[0].number_input("Latitude (optional)", value=pick[0] if pick else None, min_value=-90.0, max_value=90.0, format="%.6f")
            lon = c[1].number_input("Longitude (optional)", value=pick[1] if pick else None, min_value=-180.0, max_value=180.0, format="%.6f")
            if st.form_submit_button("Add area", type="primary"):
                ui.attempt(services.add_area, ui.db(), u["user_id"], name, loc, desc, lat, lon, ok="Parking area added.")

    with t_loc:
        if not rows:
            st.info("Add an area first.")
        else:
            with st.form("area_loc"):
                area = st.selectbox("Area", rows, format_func=lambda a: a["area_name"])
                st.caption("Uses the point you clicked on the map; if none is selected, the coordinates below.")
                c = st.columns(2)
                lat = c[0].number_input("Latitude", value=None, min_value=-90.0, max_value=90.0, format="%.6f")
                lon = c[1].number_input("Longitude", value=None, min_value=-180.0, max_value=180.0, format="%.6f")
                if st.form_submit_button("Save location", type="primary"):
                    if lat is not None and lon is not None:
                        newpos = (lat, lon)
                    else:
                        newpos = pick
                    if not newpos:
                        st.error("Click a point on the map or enter coordinates.")
                    else:
                        ui.attempt(services.update_area_location, ui.db(), u["user_id"], area["area_id"], *newpos,
                                   ok=f"Location saved for {area['area_name']}.")

    with t_slots:
        if not rows:
            st.info("Add an area first.")
        else:
            with st.form("add_slots", clear_on_submit=True):
                area = st.selectbox("Area", rows, format_func=lambda a: a["area_name"], key="sl_area")
                c = st.columns(4)
                prefix = c[0].text_input("Prefix", value="A-", max_chars=10)
                start = c[1].number_input("Start number", min_value=0, value=1, step=1)
                count = c[2].number_input("How many", min_value=1, max_value=100, value=10, step=1)
                stype = c[3].selectbox("Slot type", services.SLOT_TYPES, format_func=ui.label)
                vtype = st.selectbox("Vehicle type", services.VEHICLE_TYPES, format_func=ui.label)
                if st.form_submit_button("Create slots", type="primary"):
                    ui.attempt(services.add_slots, ui.db(), u["user_id"], area["area_id"], prefix, start, count, stype, vtype,
                               ok="Slots added.")

    st.subheader("All areas")
    ui.table(rows, [("area_name", "Area", None), ("location", "Location", None),
                    ("latitude", "Lat", lambda v: f"{float(v):.5f}" if v is not None else "—"),
                    ("longitude", "Lon", lambda v: f"{float(v):.5f}" if v is not None else "—"),
                    ("slots", "Slots", None)], "No areas yet.")


# ----------------------------------------------------------------------------- tariffs
def tariffs():
    u = ui.require("ADMIN")
    ui.header("Tariffs", "Fee = started hours × rate, capped per 24 h, free inside the grace period. "
                         "Changes apply to vehicles that enter from now on.")
    for t in ui.db().all("SELECT * FROM tariffs ORDER BY tariff_id"):
        with st.form(f"tariff{t['tariff_id']}"):
            st.markdown(f"**{ui.label(t['vehicle_type'])}**  ·  updated {ui.dt(t['updated_at'])}")
            c = st.columns([2, 2, 2, 1], vertical_alignment="bottom")
            rate = c[0].number_input(f"Rate per hour ({ui.Config.CURRENCY})", value=float(t["rate_per_hour"]), min_value=0.0, step=5.0)
            cap = c[1].number_input("Daily maximum", value=float(t["daily_max"]), min_value=0.0, step=10.0)
            grace = c[2].number_input("Grace (minutes)", value=int(t["grace_minutes"]), min_value=0, step=5)
            if c[3].form_submit_button("Save", type="primary"):
                ui.attempt(services.update_tariff, ui.db(), u["user_id"], t["tariff_id"], rate, cap, grace,
                           ok=f"{ui.label(t['vehicle_type'])} tariff updated.")


# ----------------------------------------------------------------------------- users
def users():
    u = ui.require("ADMIN")
    ui.header("Users")
    with st.expander("Create an account"):
        with st.form("create_user", clear_on_submit=True):
            c = st.columns(2)
            name = c[0].text_input("Full name", max_chars=100)
            email = c[1].text_input("Email", max_chars=120)
            c = st.columns(3)
            phone = c[0].text_input("Phone (optional)", max_chars=15)
            pw = c[1].text_input("Password", type="password")
            role = c[2].selectbox("Role", services.ROLES, format_func=ui.label, index=1)
            if st.form_submit_button("Create", type="primary"):
                ui.attempt(services.register_user, ui.db(), name, email, phone, pw, role, actor_id=u["user_id"],
                           ok="Account created.")
    rows = ui.db().all("SELECT u.*, i.status AS id_status FROM users u LEFT JOIN identity_verifications i ON i.user_id=u.user_id "
                       "WHERE u.email NOT LIKE %s ORDER BY u.role, u.full_name", ("%@walkin.local",))
    ui.table(rows, [("full_name", "Name", None), ("email", "Email", None), ("phone", "Phone", None),
                    ("role", "Role", ui.label), ("is_active", "Active", lambda v: "Yes" if v else "No"),
                    ("id_status", "ID", lambda v: ui.label(v) if v else "—"), ("created_at", "Created", ui.dt)])
    with st.form("edit_user"):
        st.markdown("**Change a role / deactivate**")
        c = st.columns([3, 2, 1, 1], vertical_alignment="bottom")
        target = c[0].selectbox("User", rows, format_func=lambda r: f"{r['full_name']} ({r['email']})")
        role = c[1].selectbox("Role", services.ROLES, format_func=ui.label)
        active = c[2].checkbox("Active", value=True)
        if c[3].form_submit_button("Update", type="primary"):
            ui.attempt(services.admin_update_user, ui.db(), u, target["user_id"], role, active, ok="User updated.")


# ----------------------------------------------------------------------------- reports
def reports():
    ui.require("ADMIN")
    ui.header("Reports", "Revenue from successful payments, and live occupancy per area.")
    today = services.now().date()
    c = st.columns(2)
    start = c[0].date_input("From", value=today - timedelta(days=29), key="rp_from")
    end = c[1].date_input("To", value=today, key="rp_to")
    if end < start:
        start, end = end, start
    rep = services.revenue_report(ui.db(), start, end)
    m = st.columns(3)
    m[0].metric("Revenue", ui.money(rep["total"]))
    m[1].metric("Payments", rep["count"])
    m[2].metric("Best day", ui.money(rep["max_day"]))

    st.subheader("Daily revenue")
    if rep["daily"]:
        df = pd.DataFrame({"Date": [r["key"] for r in rep["daily"]], "Revenue": [float(r["total"]) for r in rep["daily"]]})
        st.bar_chart(df, x="Date", y="Revenue")
    else:
        st.info("No payments in this period.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Monthly")
        ui.table(rep["monthly"], [("key", "Month", None), ("count", "Payments", None), ("total", "Revenue", ui.money)])
    with c2:
        st.subheader("By payment mode")
        ui.table([{"m": k, "t": v} for k, v in rep["by_method"].items()], [("m", "Mode", ui.label), ("t", "Revenue", ui.money)])
    st.subheader("Occupancy by area (now)")
    ui.table(services.occupancy_by_area(ui.db()),
             [("area", "Area", None), ("total", "Slots", None), ("AVAILABLE", "Available", None), ("OCCUPIED", "Occupied", None),
              ("RESERVED", "Reserved soon", None), ("MAINTENANCE", "Maintenance", None),
              ("occupancy_pct", "Occupancy", lambda v: f"{v}%")])


def audit_log():
    ui.require("ADMIN")
    ui.header("Audit log", "The latest 300 actions.")
    rows = ui.db().all("SELECT l.*, u.full_name, u.role FROM audit_logs l LEFT JOIN users u ON u.user_id=l.user_id "
                       "ORDER BY l.log_id DESC LIMIT 300")
    ui.table(rows, [("created_at", "When", lambda v: ui.dt(v, "%d %b %H:%M:%S")), ("full_name", "User", lambda v: v or "—"),
                    ("role", "Role", lambda v: ui.label(v) if v else "—"), ("action", "Action", None),
                    ("entity", "Entity", None), ("entity_id", "Id", None), ("details", "Details", None)])
