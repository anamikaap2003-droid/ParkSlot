"""Customer pages. Every query is scoped to the signed-in user."""
from datetime import datetime, time, timedelta

import streamlit as st

import maps_ui
import services
import ui


def vehicles():
    u = ui.require("CUSTOMER")
    ui.header("My vehicles", "Register the vehicles you park so you can reserve slots.")
    with st.form("add_vehicle", clear_on_submit=True):
        c = st.columns([2, 1, 2, 1.5])
        reg = c[0].text_input("Registration number", max_chars=20, placeholder="KL11AB1234")
        vtype = c[1].selectbox("Type", services.VEHICLE_TYPES, format_func=ui.label)
        model = c[2].text_input("Model (optional)", max_chars=80)
        colour = c[3].text_input("Colour (optional)", max_chars=30)
        if st.form_submit_button("Add vehicle", type="primary"):
            ui.attempt(services.add_vehicle, ui.db(), u["user_id"], u["user_id"], reg, vtype, model, colour,
                       ok="Vehicle registered.")
    rows = services.list_vehicles(ui.db(), u["user_id"])
    st.subheader("Your vehicles")
    if not rows:
        st.info("No vehicles yet.")
    for v in rows:
        with st.container(border=True):
            c = st.columns([3, 2, 2, 1.3], vertical_alignment="center")
            c[0].markdown(f"**{v['registration_no']}**  \n{v['model'] or ''} {v['colour'] or ''}")
            c[1].write(ui.label(v["vehicle_type"]))
            c[2].markdown(ui.pill("ACTIVE") if v["parked"] else "", unsafe_allow_html=True)
            if c[3].button("Remove", key=f"rm{v['vehicle_id']}"):
                ui.attempt(services.deactivate_vehicle, ui.db(), u, v["vehicle_id"], ok="Vehicle removed.")


def _next_quarter(dt_):
    dt_ = dt_.replace(second=0, microsecond=0)
    return dt_ + timedelta(minutes=(15 - dt_.minute % 15) % 15 or 15)


def reserve():
    u = ui.require("CUSTOMER")
    ui.header("Reserve a slot", "Pick your vehicle and time; only slots free for the whole period are offered.")
    mine = services.list_vehicles(ui.db(), u["user_id"])
    if not mine:
        st.info("Register a vehicle first (My vehicles).")
        return
    if services.REQUIRE_ID_FOR_RESERVATION:
        idv = services.get_identity(ui.db(), u["user_id"])
        if not idv or idv["status"] != "VERIFIED":
            st.warning("This operator requires a verified ID before you can reserve - add one under Profile → Identity.")

    if "rs_sd" not in st.session_state:             # initialise once so the defaults don't drift between reruns
        start = _next_quarter(services.now() + timedelta(minutes=15))
        st.session_state.update(rs_sd=start.date(), rs_st=start.time(),
                                rs_ed=(start + timedelta(hours=2)).date(), rs_et=(start + timedelta(hours=2)).time())

    c1, c2 = st.columns(2)
    veh = c1.selectbox("Vehicle", mine, format_func=lambda v: f"{v['registration_no']} ({ui.label(v['vehicle_type'])})")
    areas = [a for a in services.area_map_data(ui.db(), veh["vehicle_type"]) if a["total"]]
    area = c2.selectbox("Area", [None] + areas, format_func=lambda a: "Any area" if a is None
                        else f"{a['area_name']} - {a['free']} free now")
    today = services.now().date()
    if st.session_state["rs_sd"] < today:            # page left open past midnight
        st.session_state["rs_sd"] = today
    if st.session_state["rs_ed"] < st.session_state["rs_sd"]:
        st.session_state["rs_ed"] = st.session_state["rs_sd"]
    c = st.columns(4)
    sd = c[0].date_input("Start date", key="rs_sd", min_value=today)
    stime = c[1].time_input("Start time", key="rs_st", step=900)
    ed = c[2].date_input("End date", key="rs_ed", min_value=sd)
    etime = c[3].time_input("End time", key="rs_et", step=900)
    start, end = datetime.combine(sd, stime), datetime.combine(ed, etime)
    if end <= start:
        st.error("End time must be after the start time.")
        return

    slots = services.available_slots(ui.db(), veh["vehicle_type"], start, end, area["area_id"] if area else None)
    st.markdown(f"**{len(slots)}** slot(s) free from {ui.dt(start)} to {ui.dt(end)} ({ui.dur((end - start).total_seconds() // 60)})")
    if not slots:
        st.info("Nothing free for that period - try another time or area.")
        return
    slot = st.selectbox("Slot", slots, format_func=lambda s: f"{s['area_name']} / {s['slot_number']} "
                        f"({ui.label(s['slot_type'])})")
    info = next((a for a in services.area_map_data(ui.db(), veh["vehicle_type"]) if a["area_id"] == slot["area_id"]), None)
    if info and info["latitude"] is not None:
        with st.expander(f"Where is {info['area_name']}?", expanded=False):
            maps_ui.availability_map([info], vehicle_type=veh["vehicle_type"], height=280, key="rs_map")
            st.link_button("Get directions ↗", services.directions_url(info["latitude"], info["longitude"]))
    if st.button("Confirm reservation", type="primary"):
        ui.attempt(services.create_reservation, ui.db(), u, veh["vehicle_id"], slot["slot_id"], start, end,
                   ok=f"Reservation confirmed: {slot['area_name']} / {slot['slot_number']}.")


def reservations():
    u = ui.require("CUSTOMER")
    ui.header("My reservations")
    items = services.list_reservations(ui.db(), u["user_id"])
    if not items:
        st.info("No reservations yet.")
    for r in items:
        with st.container(border=True):
            c = st.columns([3, 3, 1.6, 1.2], vertical_alignment="center")
            c[0].markdown(f"**{r['registration_no']}**  \n{r['area_name']} / {r['slot_number']}")
            c[1].markdown(f"{ui.dt(r['start_time'])}  \n→ {ui.dt(r['end_time'])}")
            c[2].markdown(ui.pill(r["status"]), unsafe_allow_html=True)
            if r["status"] == "BOOKED" and c[3].button("Cancel", key=f"cx{r['reservation_id']}"):
                ui.attempt(services.cancel_reservation, ui.db(), u, r["reservation_id"], ok="Reservation cancelled.")


def history():
    u = ui.require("CUSTOMER")
    ui.header("Parking history")
    ui.open_pending_receipt()
    rows = services.search_sessions(ui.db(), user_id=u["user_id"])
    ui.table(rows, [("ticket_no", "Ticket", None), ("registration_no", "Vehicle", None),
                    ("area_name", "Area", None), ("slot_number", "Slot", None),
                    ("entry_time", "Entry", ui.dt), ("exit_time", "Exit", ui.dt), ("minutes", "Duration", ui.dur),
                    ("total_amount", "Amount", lambda v: ui.money(v) if v is not None else "—"),
                    ("session_status", "Status", ui.label)], "You have no parking sessions yet.")
    ui.receipt_picker(rows, "hist")
