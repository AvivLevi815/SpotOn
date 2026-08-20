import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _uploader_key_script():
    import streamlit as st

    from src.ui import widgets

    st.text(widgets.uploader_key("test_base"))

    if st.button("bump"):
        widgets.bump_uploader_key("test_base")
        st.rerun()


def test_uploader_key_is_stable_until_bumped():
    at = AppTest.from_function(_uploader_key_script)
    at.run()

    assert not at.exception
    assert at.text[0].value == "test_base_0"

    # Running again without bumping must not change the key.
    at.run()
    assert at.text[0].value == "test_base_0"


def test_bump_uploader_key_changes_the_key():
    at = AppTest.from_function(_uploader_key_script)
    at.run()

    at.button[0].click().run()

    assert not at.exception
    assert at.text[0].value == "test_base_1"


def _select_year_month_script():
    from datetime import date

    import streamlit as st

    from src.ui import widgets

    year, month = widgets.select_year_month("test_month", default=date(2026, 3, 15))
    st.text(f"{year}-{month:02d}")


def test_select_year_month_defaults_to_the_given_default():
    at = AppTest.from_function(_select_year_month_script)
    at.run()

    assert not at.exception
    assert at.text[0].value == "2026-03"


def test_select_year_month_reflects_user_changes():
    at = AppTest.from_function(_select_year_month_script)
    at.run()

    at.number_input(key="test_month_year").set_value(2024)
    at.selectbox(key="test_month_month").set_value(11)
    at.run()

    assert not at.exception
    assert at.text[0].value == "2024-11"
