"""Shared Streamlit helpers: per-run DB handle, flash messages, formatting, tables, slot grid, receipt dialog."""
from html import escape

import pandas as pd
import streamlit as st

import services
from config import Config

STAFF = ("PARKING_STAFF", "ADMIN")


# ----------------------------------------------------------------------------- session / db / auth
def db():
    """The database connection opened by app.py for this script run."""
    return st.session_state["_db"]


def user():
    return st.session_state.get("_user")


def require(*roles):
    """Backend permission check at the top of every page (the sidebar only hides links)."""
    u = user()
    if not u or u["role"] not in roles:
        st.error("You do not have permission to view this page.")
        st.stop()
    return u


def flash(message, kind="success"):
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flash():
    for kind, message in st.session_state.pop("_flash", []):
        {"success": st.success, "error": st.error, "info": st.info, "warning": st.warning}[kind](message)


def attempt(fn, *args, ok=None, rerun=True, **kwargs):
    """Run a service call. ServiceError -> red message and None; success -> optional flash + rerun.
    Returns (succeeded, result)."""
    try:
        result = fn(*args, **kwargs)
    except services.ServiceError as exc:
        st.error(str(exc))
        return False, None
    if ok:
        flash(ok)
    if rerun:
        st.rerun()
    return True, result


# ----------------------------------------------------------------------------- formatting
def money(v):
    return f"{Config.CURRENCY}{float(v or 0):,.2f}"


def dt(v, fmt="%d %b %Y, %H:%M"):
    return v.strftime(fmt) if v else "—"


def dur(minutes):
    if minutes is None:
        return "—"
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def label(v):
    return (v or "").replace("_", " ").title()


def header(title, subtitle=None):
    show_flash()
    st.title(title)
    if subtitle:
        st.caption(subtitle)


def table(rows, cols, empty="Nothing to show."):
    """cols: [(key, header, formatter|None)]"""
    if not rows:
        st.info(empty)
        return
    data = [{h: (f(r.get(k)) if f else r.get(k)) for k, h, f in cols} for r in rows]
    st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")


def pill(status):
    return f"<span class='pill {escape(str(status))}'>{escape(label(status))}</span>"


# ----------------------------------------------------------------------------- styling
CSS = """
<style>
:root{--ok:#2e9d62;--bad:#d64545;--warn:#d08a00;--off:#7b8794}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:600;border:1px solid}
.pill.AVAILABLE,.pill.COMPLETED,.pill.SUCCESS,.pill.CHECKED_IN,.pill.VERIFIED{color:var(--ok);background:rgba(46,157,98,.13);border-color:rgba(46,157,98,.4)}
.pill.OCCUPIED,.pill.CANCELLED,.pill.NO_SHOW,.pill.REJECTED{color:var(--bad);background:rgba(214,69,69,.13);border-color:rgba(214,69,69,.4)}
.pill.RESERVED,.pill.BOOKED,.pill.ACTIVE,.pill.PENDING_REVIEW{color:var(--warn);background:rgba(208,138,0,.14);border-color:rgba(208,138,0,.4)}
.pill.MAINTENANCE,.pill.NONE{color:var(--off);background:rgba(123,135,148,.14);border-color:rgba(123,135,148,.4)}
.slots{display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:8px;margin:6px 0 14px}
.slot{border:1.5px solid;border-radius:10px;padding:7px 9px;line-height:1.25}
.slot b{display:block;font-size:14px}.slot em{font-style:normal;font-size:11px;font-weight:700;letter-spacing:.04em}
.slot small{display:block;opacity:.75;font-size:11px}
.slot.AVAILABLE{border-color:var(--ok);background:rgba(46,157,98,.12)}.slot.OCCUPIED{border-color:var(--bad);background:rgba(214,69,69,.12)}
.slot.RESERVED{border-color:var(--warn);background:rgba(208,138,0,.13)}.slot.MAINTENANCE{border-color:var(--off);background:rgba(123,135,148,.12);border-style:dashed}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;margin:2px 0 8px}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;border:1.5px solid;margin-right:5px;vertical-align:-1px}
.legend .AVAILABLE{border-color:var(--ok);background:rgba(46,157,98,.25)}.legend .OCCUPIED{border-color:var(--bad);background:rgba(214,69,69,.25)}
.legend .RESERVED{border-color:var(--warn);background:rgba(208,138,0,.25)}.legend .MAINTENANCE{border-color:var(--off);border-style:dashed}
.bill{font-size:34px;font-weight:700;line-height:1.1}
.mono{font-variant-numeric:tabular-nums}

/* ---- ParkSlot theme: asphalt navy + parking-sign amber ---- */
:root{--amber:#FFC83D;--line:#2A3B50}
h1{font-weight:800!important;letter-spacing:-.02em}
h1::after{content:"";display:block;width:56px;height:4px;border-radius:3px;background:var(--amber);margin-top:8px}
[data-testid="stMetric"]{background:#152231;border:1px solid var(--line);border-radius:12px;padding:12px 16px}
[data-testid="stMetricLabel"] p{opacity:.7;font-size:13px}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]){border-radius:14px}
[data-testid="stSidebar"]{border-right:1px solid var(--line)}
[data-testid="stSidebar"] [aria-current="page"]{background:rgba(255,200,61,.14)!important;border-left:3px solid var(--amber)}
.stButton>button,.stFormSubmitButton>button,.stLinkButton>a{border-radius:10px;font-weight:600}
.stButton>button[kind="primary"],.stFormSubmitButton>button[kind="primary"]{color:#1A1405!important}
.stTabs [aria-selected="true"]{color:var(--amber)!important}
.bill{color:var(--amber)}
.slot{box-shadow:inset 0 -3px 0 rgba(255,255,255,.04)}
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


# ----------------------------------------------------------------------------- slot grid
def legend():
    st.markdown("<div class='legend'><span><i class='AVAILABLE'></i>Available</span><span><i class='OCCUPIED'></i>Occupied</span>"
                "<span><i class='RESERVED'></i>Reserved soon</span><span><i class='MAINTENANCE'></i>Maintenance</span></div>",
                unsafe_allow_html=True)


def slot_grid(slots, show_vehicle=False):
    """Render slots grouped by area as coloured tiles."""
    if not slots:
        st.info("No parking slots have been set up yet.")
        return
    by_area = {}
    for s in slots:
        by_area.setdefault(s["area_name"], []).append(s)
    for area, items in by_area.items():
        free = sum(1 for s in items if s["display_status"] == "AVAILABLE")
        st.markdown(f"**{escape(area)}** &nbsp;<span style='opacity:.65;font-size:13px'>{free} of {len(items)} free</span>",
                    unsafe_allow_html=True)
        tiles = []
        for s in items:
            veh = (f"<small class='mono'>{escape(s['session']['registration_no'])}</small>"
                   if show_vehicle and s.get("session") else "")
            tiles.append(f"<div class='slot {s['display_status']}' title='{escape(label(s['slot_type']))}'>"
                         f"<b>{escape(s['slot_number'])}</b><em>{s['display_status']}</em>"
                         f"<small>{escape(label(s['slot_type']))} · {escape(label(s['vehicle_type']))}</small>{veh}</div>")
        st.markdown(f"<div class='slots'>{''.join(tiles)}</div>", unsafe_allow_html=True)


def stats_row(stats):
    c = st.columns(5)
    c[0].metric("Total slots", stats["total"])
    c[1].metric("Available", stats["AVAILABLE"])
    c[2].metric("Occupied", stats["OCCUPIED"])
    c[3].metric("Reserved soon", stats["RESERVED"])
    c[4].metric("Occupancy", f"{stats['occupancy_pct']}%")


# ----------------------------------------------------------------------------- receipts
def receipt_text(r):
    return "\n".join([
        "PARKING RECEIPT", f"{r['receipt_number']}  ·  {dt(r['issue_date'])}", "-" * 40,
        f"Ticket    : {r['ticket_no']}", f"Vehicle   : {r['registration_no']} ({label(r['vehicle_type'])})",
        f"Owner     : {r['owner_name']}", f"Slot      : {r['area_name']} / {r['slot_number']}",
        f"Entry     : {dt(r['entry_time'])}", f"Exit      : {dt(r['exit_time'])}", f"Duration  : {dur(r['minutes'])}",
        f"Rate      : {money(r['rate_per_hour'])} / hour", f"Payment   : {label(r['payment_method'])} · {label(r['payment_status'])}",
        *([f"Reference : {r['transaction_reference']}"] if r.get("transaction_reference") else []),
        "-" * 40, f"TOTAL PAID: {money(r['amount'])}"])


def load_receipt(payment_id):
    """Receipt dict, or None if it does not exist or a customer asks for somebody else's."""
    r = services.get_receipt(db(), payment_id)
    u = user()
    if not r or (u["role"] == "CUSTOMER" and r["user_id"] != u["user_id"]):
        return None
    r["minutes"] = int((r["exit_time"] - r["entry_time"]).total_seconds() // 60)
    return r


@st.dialog("Parking receipt")
def receipt_dialog(r):
    """Takes the finished receipt dict (not a DB handle) because dialogs re-run without the main script."""
    st.caption(f"{r['receipt_number']} · {dt(r['issue_date'])}")
    st.code(receipt_text(r), language=None)
    st.download_button("Download receipt", receipt_text(r), file_name=f"{r['receipt_number']}.txt")


def open_pending_receipt():
    """Open the receipt requested by a previous run (e.g. right after an exit), once."""
    pid = st.session_state.pop("_open_receipt", None)
    if pid:
        r = load_receipt(pid)
        if r:
            receipt_dialog(r)


def receipt_picker(rows, key):
    """Select box + button listing the receipts among session rows."""
    paid = [r for r in rows if r.get("payment")]
    if not paid:
        return
    opts = {f"{r['ticket_no']} · {r['registration_no']} · {dt(r['exit_time'], '%d %b %H:%M')}": r["payment"]["payment_id"] for r in paid}
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    pick = c1.selectbox("View receipt", list(opts), key=f"{key}_sel")
    if c2.button("Open receipt", key=f"{key}_btn"):
        st.session_state["_open_receipt"] = opts[pick]
        st.rerun()
