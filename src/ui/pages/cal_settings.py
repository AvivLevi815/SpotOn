import sys
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.domain import cal_credentials


def main():
    st.title("CAL Auto-Fetch Settings")
    st.caption(
        "Credentials are stored in the OS keychain via `keyring`, never in a "
        "file — used to log into CAL and pull the current month's transactions."
    )

    if "cal_credentials_message" in st.session_state:
        st.success(st.session_state.pop("cal_credentials_message"))

    existing = cal_credentials.get_credentials()
    if existing is not None:
        st.info(f"Credentials are set for username **{existing[0]}**.")
    else:
        st.warning("No CAL credentials saved yet — auto-fetch can't run until you set them.")

    with st.form("cal_credentials_form", clear_on_submit=True):
        username = st.text_input("CAL username", key="cal_username_input")
        password = st.text_input("CAL password", type="password", key="cal_password_input")
        submitted = st.form_submit_button("Save credentials", type="primary")

    if submitted:
        if not username or not password:
            st.error("Both username and password are required.")
        else:
            cal_credentials.set_credentials(username, password)
            st.session_state["cal_credentials_message"] = "CAL credentials saved."
            st.rerun()

    if existing is not None and st.button("Forget saved credentials", key="cal_forget_credentials_button"):
        cal_credentials.clear_credentials()
        st.session_state["cal_credentials_message"] = "CAL credentials cleared."
        st.rerun()


main()
