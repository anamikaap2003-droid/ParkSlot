"""Script executed by Streamlit's AppTest: mimics app.main() for ONE page function.
Controlled with env vars  PAGE=<module.function>  and  USER_EMAIL=<login email>."""
import importlib
import os

import streamlit as st

import db as database
import ui
from config import as_dict

conn = database.connect(as_dict())
st.session_state["_db"] = conn
try:
    user = conn.one("SELECT * FROM users WHERE email=%s AND is_active=1", (os.environ["USER_EMAIL"],))
    st.session_state["_user"] = user
    ui.inject_css()
    module, func = os.environ["PAGE"].split(".")
    getattr(importlib.import_module(module), func)()
finally:
    conn.close()
