"""Parking staff (and admin) operations: entry, exit, live records, search, reservations, slots, ID review."""
from datetime import datetime, time

import streamlit as st

import identity
import services
import ui


# ----------------------------------------------------------------------------- entry
def entry():
    u = ui.require(*ui.STAFF)
    ui.header("Vehicle entry", "Known vehicles are recognised; new ones are registered on the spot. "
                               "Leave the slot on Auto to take the first free matching slot.")
    n = st.session_state.setdefault("_entry_n", 0)           # bumping n gives a fresh, empty form after success
    free = ui.db().all("SELECT * FROM v_available_slots ORDER BY slot_id")
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.form(f"entry_{n}"):
            reg = st.text_input("Registration number", max_chars=20, placeholder="KL11AB1234", key=f"e_reg_{n}")
            st.caption("New vehicle only - fill the next three fields:")
            c = st.columns(3)
            vtype = c[0].selectbox("Vehicle type", services.VEHICLE_TYPES, format_func=ui.label, key=f"e_vt_{n}")
            owner = c[1].text_input("Owner name", max_chars=100, key=f"e_ow_{n}")
            phone = c[2].text_input("Owner phone", max_chars=15, key=f"e_ph_{n}")
            c = st.columns(2)
            stype = c[0].selectbox("Slot type (auto-assign)", [t for t in services.SLOT_TYPES if t != "RESERVED"],
                                   format_func=ui.label, key=f"e_st_{n}")
            slot = c[1].selectbox("Or choose a slot", [None] + free, key=f"e_sl_{n}",
                                  format_func=lambda s: "Auto - first free slot" if s is None else
                                  f"{s['area_name']} / {s['slot_number']} ({ui.label(s['slot_type'])}, {ui.label(s['vehicle_type'])})")
            go = st.form_submit_button("Issue ticket", type="primary")
        if go:
            ok, s = ui.attempt(services.vehicle_entry, ui.db(), u["user_id"], reg, vtype, owner, phone, stype,
                               slot["slot_id"] if slot else None, rerun=False)
            if ok:
                ui.flash(f"Ticket {s['ticket_no']} issued: {s['registration_no']} → {s['area_name']} / slot {s['slot_number']}.")
                st.session_state["_entry_n"] = n + 1
                st.rerun()
    with right:
        st.subheader("Latest entries")
        latest = services.active_sessions(ui.db())[-5:][::-1]
        ui.table(latest, [("ticket_no", "Ticket", None), ("registration_no", "Vehicle", None),
                          ("slot_number", "Slot", None), ("entry_time", "Entered", lambda v: ui.dt(v, "%H:%M"))],
                 "Nothing parked.")


# ----------------------------------------------------------------------------- exit
def exit_vehicle():
    u = ui.require(*ui.STAFF)
    ui.header("Vehicle exit", "Find the active ticket by ticket id or registration number.")
    ui.open_pending_receipt()
    if st.session_state.pop("_clear_exit", False):
        st.session_state["exit_q"] = ""
    q = st.text_input("Ticket id or registration number", key="exit_q", placeholder="T000001 or KL11AB1234").strip()
    if not q:
        return
    try:
        s = services.find_active_session(ui.db(), q)
    except services.ServiceError as exc:
        st.error(str(exc))
        return
    with st.container(border=True):
        st.subheader(f"{s['ticket_no']} · {s['registration_no']}")
        c = st.columns(4)
        c[0].metric("Slot", f"{s['area_name']} / {s['slot_number']}")
        c[1].metric("Owner", s["owner_name"])
        c[2].metric("Entry", ui.dt(s["entry_time"], "%d %b %H:%M"))
        c[3].metric("Parked so far", ui.dur(s["minutes"]))
        st.caption(f"Amount due now ({ui.money(s['rate_per_hour'])}/h, {s['grace_minutes']} min grace). "
                   "The final amount is fixed when you confirm.")
        st.markdown(f"<div class='bill'>{ui.money(s['est_amount'])}</div>", unsafe_allow_html=True)
        with st.form("exit_form"):
            c = st.columns(2)
            method = c[0].selectbox("Payment mode", services.PAY_METHODS, format_func=ui.label)
            ref = c[1].text_input("Reference (optional)", max_chars=100, placeholder="UPI / card ref")
            go = st.form_submit_button("Record payment & release slot", type="primary")
        if go:
            ok, pid = ui.attempt(services.vehicle_exit, ui.db(), u["user_id"], s["session_id"], method, ref, rerun=False)
            if ok:
                ui.flash("Payment recorded and slot released.")
                st.session_state["_open_receipt"] = pid
                st.session_state["_clear_exit"] = True
                st.rerun()


# ----------------------------------------------------------------------------- live records
def parked():
    ui.require(*ui.STAFF)
    ui.header("Parked now")
    rows = services.active_sessions(ui.db())
    st.metric("Vehicles inside", len(rows))
    ui.table(rows, [("ticket_no", "Ticket", None), ("registration_no", "Vehicle", None),
                    ("vehicle_type", "Type", ui.label), ("owner_name", "Owner", None), ("owner_phone", "Phone", None),
                    ("area_name", "Area", None), ("slot_number", "Slot", None), ("entry_time", "Entered", ui.dt),
                    ("minutes", "Parked", ui.dur), ("est_amount", "Due now", ui.money)], "No vehicles are parked.")


def search():
    ui.require(*ui.STAFF)
    ui.header("Search", "By registration number, ticket id, slot number or entry date.")
    ui.open_pending_receipt()
    c = st.columns([3, 1, 1.5], vertical_alignment="bottom")
    q = c[0].text_input("Registration / ticket / slot", key="sr_q").strip()
    use_date = c[1].checkbox("Filter by date", key="sr_ud")
    d = c[2].date_input("Entry date", key="sr_d", disabled=not use_date)
    if not (q or use_date):
        st.info("Type something to search.")
        return
    rows = services.search_sessions(ui.db(), q=q or None, date=datetime.combine(d, time.min) if use_date else None)
    st.subheader(f"{len(rows)} session(s)")
    ui.table(rows, [("ticket_no", "Ticket", None), ("registration_no", "Vehicle", None), ("owner_name", "Owner", None),
                    ("area_name", "Area", None), ("slot_number", "Slot", None), ("entry_time", "Entry", ui.dt),
                    ("exit_time", "Exit", ui.dt), ("minutes", "Duration", ui.dur),
                    ("total_amount", "Amount", lambda v: ui.money(v) if v is not None else "—"),
                    ("session_status", "Status", ui.label)])
    ui.receipt_picker(rows, "sr")
    if q:
        veh = services.list_vehicles(ui.db(), q=q)
        if veh:
            st.subheader("Matching vehicles")
            ui.table(veh, [("registration_no", "Vehicle", None), ("vehicle_type", "Type", ui.label),
                           ("owner_name", "Owner", None), ("owner_phone", "Phone", None),
                           ("parked", "Parked now", lambda v: "Yes" if v else "No")])


def vehicles():
    ui.require(*ui.STAFF)
    ui.header("Vehicles")
    q = st.text_input("Filter by registration or owner", key="vh_q").strip()
    ui.table(services.list_vehicles(ui.db(), q=q or None),
             [("registration_no", "Vehicle", None), ("vehicle_type", "Type", ui.label), ("model", "Model", None),
              ("colour", "Colour", None), ("owner_name", "Owner", None), ("owner_phone", "Phone", None),
              ("parked", "Parked now", lambda v: "Yes" if v else "No")], "No vehicles found.")


# ----------------------------------------------------------------------------- reservations
def reservations():
    u = ui.require(*ui.STAFF)
    ui.header("Reservations", "Check customers in when they arrive; mark no-shows once the start time has passed.")
    view = st.segmented_control("Show", ["Open", "All"], default="Open", key="rv_view") or "Open"
    items = services.list_reservations(ui.db(), only_open=view == "Open")
    if not items:
        st.info("No reservations.")
    now = services.now()
    for r in items:
        rid = r["reservation_id"]
        with st.container(border=True):
            c = st.columns([2.4, 2.4, 1.6, 3.2], vertical_alignment="center")
            c[0].markdown(f"**{r['registration_no']}**  \n{r['owner_name']}")
            c[1].markdown(f"{r['area_name']} / {r['slot_number']}  \n{ui.dt(r['start_time'])} → {ui.dt(r['end_time'], '%H:%M')}")
            c[2].markdown(ui.pill(r["status"]), unsafe_allow_html=True)
            if r["status"] == "BOOKED":
                b = c[3].columns(3)
                if b[0].button("Check in", key=f"ci{rid}", type="primary"):
                    ok, s = ui.attempt(services.vehicle_entry, ui.db(), u["user_id"], r["registration_no"],
                                       reservation_id=rid, rerun=False)
                    if ok:
                        ui.flash(f"Checked in. Ticket {s['ticket_no']} - slot {s['slot_number']}.")
                        st.rerun()
                if b[1].button("No-show", key=f"ns{rid}", disabled=now < r["start_time"]):
                    ui.attempt(services.mark_no_show, ui.db(), u, rid, ok="Marked as no-show.")
                if b[2].button("Cancel", key=f"cx{rid}"):
                    ui.attempt(services.cancel_reservation, ui.db(), u, rid, ok="Reservation cancelled.")


# ----------------------------------------------------------------------------- slot maintenance
def manage_slots():
    u = ui.require(*ui.STAFF)
    ui.header("Manage slots", "Put a slot into maintenance or back in service. Only an administrator can deactivate a slot.")
    areas = ui.db().all("SELECT * FROM parking_areas ORDER BY area_name")
    area = st.selectbox("Area", [None] + areas, format_func=lambda a: "All areas" if a is None else a["area_name"])
    sql = ("SELECT s.*, a.area_name FROM parking_slots s JOIN parking_areas a ON a.area_id=s.area_id "
           + ("WHERE s.area_id=%s " if area else "") + "ORDER BY a.area_name, s.slot_id")
    rows = ui.db().all(sql, (area["area_id"],) if area else ())
    ui.table(rows, [("area_name", "Area", None), ("slot_number", "Slot", None), ("slot_type", "Type", ui.label),
                    ("vehicle_type", "Vehicle", ui.label), ("slot_status", "Status", ui.label),
                    ("is_active", "In service", lambda v: "Yes" if v else "No")], "No slots.")
    if not rows:
        return
    actions = ["Set AVAILABLE", "Set MAINTENANCE"] + (["Activate slot", "Deactivate slot"] if u["role"] == "ADMIN" else [])
    with st.form("slot_action"):
        c = st.columns([3, 2, 1], vertical_alignment="bottom")
        slot = c[0].selectbox("Slot", rows, format_func=lambda s: f"{s['area_name']} / {s['slot_number']} - "
                              f"{ui.label(s['slot_status'])}{'' if s['is_active'] else ' (inactive)'}")
        action = c[1].selectbox("Action", actions)
        go = c[2].form_submit_button("Apply", type="primary")
    if go:
        if action.startswith("Set"):
            ui.attempt(services.set_slot_status, ui.db(), u["user_id"], slot["slot_id"], action.split()[1],
                       ok="Slot updated.")
        elif u["role"] != "ADMIN":                                    # backend check, not just a hidden option
            st.error("Only an administrator can activate or deactivate slots.")
        else:
            ui.attempt(services.set_slot_active, ui.db(), u["user_id"], slot["slot_id"], action.startswith("Activate"),
                       ok="Slot updated.")


# ----------------------------------------------------------------------------- ID review
def id_review():
    u = ui.require(*ui.STAFF)
    ui.header("ID review (optional)",
              "Customers may add an ID. Compare it with their physical card at the counter, then approve or reject. "
              "Only the type and last 4 characters are stored.")
    view = st.segmented_control("Show", ["Pending", "Verified", "Rejected", "All"], default="Pending", key="idr_view") or "Pending"
    status = {"Pending": "PENDING_REVIEW", "Verified": "VERIFIED", "Rejected": "REJECTED", "All": None}[view]
    rows = services.list_identities(ui.db(), status)
    if not rows:
        st.info("Nothing here.")
    for r in rows:
        uid = r["user_id"]
        with st.container(border=True):
            c = st.columns([3, 3, 2])
            c[0].markdown(f"**{r['full_name']}**  \n{r['email']}  \n{r['phone'] or ''}")
            c[1].markdown(f"{identity.ID_TYPES[r['id_type']]}  \n<span class='mono'>{r['masked']}</span>  \n"
                          f"Name on ID: {r['name_on_id'] or '—'}", unsafe_allow_html=True)
            c[2].markdown(ui.pill(r["status"]) + f"  \nSubmitted {ui.dt(r['submitted_at'], '%d %b %H:%M')}", unsafe_allow_html=True)
            if r["name_on_id"] and r["name_on_id"].strip().lower() != r["full_name"].strip().lower():
                st.warning("The name on the ID differs from the account name - check the card carefully.")
            if r["status"] == "PENDING_REVIEW":
                n = st.text_input("Note (optional)", max_chars=200, key=f"idn{uid}")
                b = st.columns([1, 1, 4])
                if b[0].button("Approve", key=f"ida{uid}", type="primary"):
                    ui.attempt(services.review_identity, ui.db(), u, uid, True, n, ok="ID verified.")
                if b[1].button("Reject", key=f"idr{uid}"):
                    ui.attempt(services.review_identity, ui.db(), u, uid, False, n, ok="ID rejected.")
            elif r["reviewer_name"]:
                st.caption(f"Reviewed by {r['reviewer_name']} on {ui.dt(r['reviewed_at'])}"
                           f"{' · ' + r['review_note'] if r['review_note'] else ''}")
