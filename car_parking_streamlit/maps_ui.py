"""Map rendering for the Streamlit pages (OpenStreetMap tiles via folium - no API key needed).

`availability_map()` draws every parking area as a coloured marker (green = plenty free, amber = nearly
full, red = full, grey = no slots) with a popup (free slots, rate, directions link).  It can also return the
point the user clicked, which the pages use for "find parking near this point" and for placing an area.
If `streamlit-folium` is not installed the app falls back to Streamlit's built-in `st.map` (no popups/clicks).
"""
from html import escape

import pandas as pd
import streamlit as st

import services
from config import Config

try:  # the interactive map is optional - the app still works without it
    import folium
    from streamlit_folium import st_folium
except ImportError:  # pragma: no cover
    folium = st_folium = None


def _colour(area):
    if not area["total"]:
        return "gray"
    free = area["free"]
    if free == 0:
        return "red"
    return "green" if free / area["total"] >= 0.25 else "orange"


def _popup(area, vehicle_type):
    rows = "".join(f"<tr><td>{escape(t.title())}</td><td style='text-align:right'>{v['free']}/{v['total']}</td></tr>"
                   for t, v in sorted(area["by_type"].items()))
    rate = f"<br>Rate: {Config.CURRENCY}{area['rate']}/h ({escape(vehicle_type.title())})" if area.get("rate") else ""
    link = services.directions_url(area["latitude"], area["longitude"])
    return (f"<div style='min-width:190px;font-family:system-ui;font-size:13px'>"
            f"<b style='font-size:14px'>{escape(area['area_name'])}</b><br>{escape(area['location'] or '')}"
            f"<br><b>{area['free']}</b> of {area['total']} slots free{rate}"
            f"<table style='width:100%;margin-top:6px'>{rows}</table>"
            f"<a href='{link}' target='_blank' rel='noopener'>Get directions ↗</a></div>")


def _centre(areas, origin):
    pts = [(a["latitude"], a["longitude"]) for a in areas if a["latitude"] is not None]
    if origin:
        pts.append(origin)
    if not pts:
        return (Config.MAP_DEFAULT_LAT, Config.MAP_DEFAULT_LON), pts
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)), pts


def availability_map(areas, origin=None, vehicle_type=None, height=460, key="map", pick_label=None,
                     marker_at=None):
    """Draw the map. Returns the (lat, lon) the user last clicked on the map, or None.

    areas      - output of services.area_map_data()
    origin     - (lat, lon) 'you are here' pin
    marker_at  - (lat, lon) pin for a location being chosen (admin placing an area)
    pick_label - caption shown above the map when clicking is meaningful
    """
    located = [a for a in areas if a["latitude"] is not None and a["longitude"] is not None]
    if folium is None:
        if located or origin:
            df = pd.DataFrame([{"lat": a["latitude"], "lon": a["longitude"]} for a in located] +
                              ([{"lat": origin[0], "lon": origin[1]}] if origin else []))
            st.map(df, height=height)
        st.caption("Install `streamlit-folium` for popups and click-to-pick on the map.")
        return None

    centre, pts = _centre(located, origin or marker_at)
    m = folium.Map(location=centre, zoom_start=14, tiles="OpenStreetMap", control_scale=True)
    for a in located:
        folium.Marker(
            (a["latitude"], a["longitude"]),
            popup=folium.Popup(_popup(a, vehicle_type), max_width=280),
            tooltip=f"{a['area_name']} - {a['free']} free",
            icon=folium.Icon(color=_colour(a), icon="car", prefix="fa"),
        ).add_to(m)
    if origin:
        folium.Marker(origin, tooltip="Your location", icon=folium.Icon(color="blue", icon="user", prefix="fa")).add_to(m)
    if marker_at:
        folium.Marker(marker_at, tooltip="Selected location",
                      icon=folium.Icon(color="purple", icon="thumb-tack", prefix="fa")).add_to(m)
    if len(pts) > 1:
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        m.fit_bounds([(min(lats), min(lons)), (max(lats), max(lons))], padding=(30, 30), max_zoom=16)
    if pick_label:
        st.caption(pick_label)
    out = st_folium(m, height=height, use_container_width=True, key=key, returned_objects=["last_clicked"])
    click = (out or {}).get("last_clicked")
    return (round(click["lat"], 6), round(click["lng"], 6)) if click else None


def legend():
    st.markdown(
        "<div style='display:flex;gap:14px;flex-wrap:wrap;font-size:13px;margin:4px 0 8px'>"
        "<span>🟢 plenty free</span><span>🟠 nearly full</span><span>🔴 full</span>"
        "<span>🔵 your location</span><span>🟣 selected point</span></div>", unsafe_allow_html=True)
