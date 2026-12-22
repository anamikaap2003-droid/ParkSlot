"""Sign in / create account (shown only while signed out)."""
import streamlit as st

import identity
import services
import ui


def _id_fields(prefix):
    """Optional identity inputs shared by the register form and the profile page."""
    id_type = st.selectbox("ID type", list(identity.ID_TYPES), format_func=identity.ID_TYPES.get, key=f"{prefix}_type")
    number = st.text_input("ID number", type="password", max_chars=24, key=f"{prefix}_number",
                           help="Only the ID type and the last 4 characters are stored - never the full number.")
    name = st.text_input("Name as printed on the ID (optional)", max_chars=100, key=f"{prefix}_name")
    return id_type, number, name


def login_page():
    ui.show_flash()
    st.title("🅿️ ParkSlot")
    st.caption("Car parking slot management")
    signin, register = st.tabs(["Sign in", "Create account"])

    with signin:
        with st.form("login"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            go = st.form_submit_button("Sign in", type="primary")
        if go:
            try:
                found = services.authenticate(ui.db(), email, password)
            except services.ServiceError as exc:
                st.error(str(exc))
            else:
                if found:
                    for k in [k for k in st.session_state if k != "_db"]:   # fresh state for the new session
                        del st.session_state[k]
                    st.session_state["_uid"] = found["user_id"]
                    st.rerun()
                else:
                    st.error("Invalid email or password.")
        # with st.expander("Demo logins"):
        #     st.code("admin@parking.local     Admin@123\nstaff@parking.local     Staff@123\ncustomer@parking.local  Customer@123",
        #             language=None)
        #     st.caption("These exist only in the demo data - change them before real use.")

    with register:
        st.caption("For vehicle owners. Staff accounts are created by an administrator.")
        with st.form("register"):
            name = st.text_input("Full name", max_chars=100)
            email = st.text_input("Email", max_chars=120, key="reg_email")
            phone = st.text_input("Phone (optional)", max_chars=15)
            c1, c2 = st.columns(2)
            pw = c1.text_input("Password", type="password", key="reg_pw")
            confirm = c2.text_input("Confirm password", type="password")
            st.caption("At least 8 characters with a letter and a digit.")
            with st.expander("Add an ID now (optional)"):
                st.caption("You can skip this and add it later under Profile. Staff confirm IDs at the counter.")
                id_type, id_number, id_name = _id_fields("reg_id")
            go = st.form_submit_button("Create account", type="primary")
        if go:
            if pw != confirm:
                st.error("Passwords do not match.")
            else:
                ok, uid = ui.attempt(services.register_user, ui.db(), name, email, phone, pw, rerun=False)
                if ok:
                    if id_number.strip():
                        try:
                            services.submit_identity(ui.db(), {"user_id": uid, "full_name": name}, id_type, id_number, id_name)
                            ui.flash("ID saved - staff will confirm it at the counter.", "info")
                        except services.ServiceError as exc:
                            ui.flash(f"Your account was created, but the ID was not saved: {exc}", "warning")
                    ui.flash("Account created. You can sign in now.")
                    st.rerun()
