"""
CAL (Visa Cal, cal-online.co.il) login + transaction fetch.

None of this is documented by CAL — it's reconstructed from a research
pass over the open-source `israeli-bank-scrapers` project's CAL
implementation (MIT licensed; read for reference, nothing here is copied —
this is fresh Python). CAL's site is not an HTML page to scrape: a real
browser is used only to log in and capture an auth token, then every
actual piece of data comes back from plain JSON REST calls.

IMPORTANT — verification status: the login flow (URLs, form selectors,
error text) and the two API endpoints/headers are reasonably well
specified by that research. The exact *shape* of a couple of nested JSON
fields (immediate-debit transactions, amount sign convention, the date
field's format) could not be pinned down with full confidence and are
marked NOTE: below. This module has never been run against the real
site — it needs a first live run, with the account owner present, before
any of the numbers it produces should be trusted. See CalScraperError.
"""

import time
from datetime import date, datetime

import httpx
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

LOGIN_URL = "https://www.cal-online.co.il/"
API_BASE = "https://api.cal-online.co.il"
TRANSACTIONS_ENDPOINT = f"{API_BASE}/Transactions/api/transactionsDetails/getCardTransactionsDetails"
CLEARANCE_ENDPOINT = f"{API_BASE}/Transactions/api/approvals/getClearanceRequests"

# Hardcoded in CAL's own frontend bundle — not a secret, not user-specific,
# every client of CAL's web app sends this same value.
X_SITE_ID = "09031987-273E-2311-906C-8AF85B17C8D9"
API_ORIGIN = "https://digital-web.cal-online.co.il"

INVALID_PASSWORD_TEXT = "שם המשתמש או הסיסמה שהוזנו שגויים"
PASSWORD_CHANGE_TEXT = "הגיע הזמן לסיסמה חדשה"

# trnTypeCode values observed to represent a credit/refund rather than a
# regular charge — sign convention only, not otherwise used.
_CREDIT_TYPE_CODES = {"credit", "refund"}


class CalScraperError(RuntimeError):
    """
    Raised for anything suggesting CAL's site has drifted from the
    reverse-engineered flow this module assumes (a selector not found, an
    API response missing an expected field) — deliberately loud rather
    than silently returning wrong or empty data, since nothing here is
    CAL-documented and a private script has no community of users
    patching it the way a maintained library would.
    """


class CalLoginError(CalScraperError):
    """Login itself failed — wrong credentials, or CAL is demanding a password change first."""


def fetch_current_month_transactions(
    username: str, password: str, today: date | None = None, headless: bool = False,
) -> list[dict]:
    """
    Logs into CAL and returns every transaction (completed and pending)
    for the current calendar month, across every card on the account, in
    the same row-dict shape src/parsers/cal.py produces (date,
    business_name, original_amount, original_currency, charged_amount,
    charged_currency, is_cash) — ready to pass straight to
    cal_fetch.fetch_and_ingest(). headless=False by default: a visible
    browser is less likely to trip CAL's bot detection than a headless
    one, per the reference research.
    """

    target = today or date.today()
    token, cards = _login_and_capture_token(username, password, headless=headless)

    rows: list[dict] = []
    with httpx.Client(timeout=30.0) as client:
        headers = _api_headers(token)
        for card in cards:
            card_unique_id = card["cardUniqueId"]
            for raw in _fetch_completed_transactions(client, headers, card_unique_id, target.year, target.month):
                rows.append(_normalize_completed_row(raw))
            for raw in _fetch_pending_transactions(client, headers, card_unique_id):
                rows.append(_normalize_pending_row(raw))

    return rows


# ---------------------------------------------------------------------
# Login (real browser, once, to capture an auth token)
# ---------------------------------------------------------------------

def _login_and_capture_token(username: str, password: str, headless: bool) -> tuple[str, list[dict]]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            page = browser.new_context().new_page()
            captured = {}
            page.on("request", lambda request: _capture_sso_token(request, captured))

            page.goto(LOGIN_URL)
            _dismiss_tutorial_overlay(page)
            page.click("#ccLoginDesktopBtn")

            frame = _wait_for_connect_frame(page)
            frame.click("#regular-login")
            frame.fill('[formcontrolname="userName"]', username)
            frame.fill('[formcontrolname="password"]', password)
            frame.click('button[type="submit"]')

            _wait_for_login_outcome(page, frame)

            token = captured.get("token") or _read_token_from_session_storage(page)
            if not token:
                raise CalScraperError("Logged in but couldn't capture an auth token.")

            cards = _read_cards_from_session_storage(page)
            if not cards:
                raise CalScraperError("Logged in but found no cards in session storage.")

            return token, cards
        finally:
            browser.close()


def _capture_sso_token(request, captured: dict) -> None:
    if "connect.cal-online.co.il/col-rest/calconnect/authentication/SSO" not in request.url:
        return
    auth_header = request.headers.get("authorization")
    if auth_header:
        captured["token"] = auth_header


def _dismiss_tutorial_overlay(page) -> None:
    try:
        page.click("button.btn-close", timeout=3000)
    except PlaywrightTimeoutError:
        pass  # overlay wasn't shown this time — not an error


def _wait_for_connect_frame(page, timeout_ms: int = 10000):
    try:
        return page.wait_for_event(
            "framenavigated", predicate=lambda frame: "connect" in frame.url, timeout=timeout_ms,
        )
    except PlaywrightTimeoutError:
        raise CalScraperError("Could not find the CAL login iframe — site structure may have changed.")


def _wait_for_login_outcome(page, frame, timeout_ms: int = 20000) -> None:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if "/dashboard" in page.url:
            return

        error_text = _try_inner_text(frame, "div.general-error > div")
        if error_text and INVALID_PASSWORD_TEXT in error_text:
            raise CalLoginError("CAL rejected the username/password.")

        change_password_text = _try_inner_text(frame, ".change-password-subtitle")
        if change_password_text and PASSWORD_CHANGE_TEXT in change_password_text:
            raise CalLoginError(
                "CAL is requiring a password change before login can continue — "
                "this has to be done manually on cal-online.co.il first."
            )

        page.wait_for_timeout(500)

    raise CalScraperError(f"Login didn't reach the dashboard within {timeout_ms}ms (current URL: {page.url}).")


def _try_inner_text(frame, selector: str) -> str | None:
    try:
        return frame.locator(selector).first.inner_text(timeout=500)
    except PlaywrightTimeoutError:
        return None


def _read_token_from_session_storage(page) -> str | None:
    data = _read_session_storage_json(page, "auth-module")
    if not data:
        return None
    return (data.get("auth") or {}).get("calConnectToken")


def _read_cards_from_session_storage(page) -> list[dict]:
    data = _read_session_storage_json(page, "init")
    if not data:
        return []
    return (data.get("result") or {}).get("cards") or []


def _read_session_storage_json(page, key: str):
    return page.evaluate(
        "(key) => { const raw = sessionStorage.getItem(key); return raw ? JSON.parse(raw) : null; }",
        key,
    )


# ---------------------------------------------------------------------
# Data (plain HTTP, no browser needed once the token is captured)
# ---------------------------------------------------------------------

def _api_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"CALAuthScheme {token}",
        "X-Site-Id": X_SITE_ID,
        "Origin": API_ORIGIN,
        "Referer": f"{API_ORIGIN}/",
        "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
        "Content-Type": "application/json",
    }


def _fetch_completed_transactions(client: httpx.Client, headers: dict, card_unique_id: str, year: int, month: int) -> list[dict]:
    response = client.post(
        TRANSACTIONS_ENDPOINT, json={"cardUniqueId": card_unique_id, "month": month, "year": year}, headers=headers,
    )
    response.raise_for_status()
    payload = response.json()

    try:
        bank_accounts = payload["result"]["bankAccounts"]
    except (KeyError, TypeError) as exc:
        raise CalScraperError(f"Unexpected getCardTransactionsDetails response shape: missing {exc}") from exc

    rows = []
    for account in bank_accounts:
        for debit_date in account.get("debitDates") or []:
            rows.extend(debit_date.get("transactions") or [])

        # NOTE: verified shape for immidiateDebits.debitDays[] wasn't
        # available from the research pass — this assumes each debitDay
        # holds its own "transactions" list, same as debitDates. Check
        # against a real response on first live run.
        immediate = account.get("immidiateDebits") or {}
        for debit_day in immediate.get("debitDays") or []:
            rows.extend(debit_day.get("transactions") or [])

    return rows


def _fetch_pending_transactions(client: httpx.Client, headers: dict, card_unique_id: str) -> list[dict]:
    response = client.post(
        CLEARANCE_ENDPOINT, json={"cardUniqueIDArray": [card_unique_id]}, headers=headers,
    )
    response.raise_for_status()
    payload = response.json()

    try:
        cards_list = payload["result"]["cardsList"]
    except (KeyError, TypeError) as exc:
        raise CalScraperError(f"Unexpected getClearanceRequests response shape: missing {exc}") from exc

    rows = []
    for card in cards_list:
        rows.extend(card.get("authDetalisList") or [])
    return rows


# ---------------------------------------------------------------------
# Normalization: CAL's JSON -> src/parsers/cal.py's row-dict contract
# ---------------------------------------------------------------------

def _normalize_completed_row(raw: dict) -> dict:
    original_amount = _signed_amount(raw)

    charged_raw = raw.get("amtBeforeConvAndIndex")
    charged_amount = -float(charged_raw) if charged_raw is not None else float("nan")

    return {
        "date": _parse_cal_date(raw["trnPurchaseDate"]),
        "business_name": (raw.get("merchantName") or "").strip(),
        "original_amount": original_amount,
        "original_currency": raw.get("trnCurrencySymbol") or "ILS",
        "charged_amount": charged_amount,
        "charged_currency": raw.get("debCrdCurrencySymbol") or raw.get("trnCurrencySymbol") or "ILS",
        "is_cash": False,
    }


def _normalize_pending_row(raw: dict) -> dict:
    return {
        "date": _parse_cal_date(raw["trnPurchaseDate"]),
        "business_name": (raw.get("merchantName") or "").strip(),
        "original_amount": _signed_amount(raw),
        "original_currency": raw.get("trnCurrencySymbol") or "ILS",
        # Not yet settled. Deliberately NaN here (not raw["trnAmt"], which
        # is what the reference library uses for a pending row) to match
        # this project's own established convention — see
        # src/parsers/cal.py and docs/decisions/2026-08-20: NaN means
        # "genuinely unknown," which fx.to_nis()/validation both already
        # know how to treat as a deliberate, allowed value.
        "charged_amount": float("nan"),
        "charged_currency": raw.get("trnCurrencySymbol") or "ILS",
        "is_cash": False,
    }


def _signed_amount(raw: dict) -> float:
    # NOTE: sign convention (which trnTypeCode values are "credit-type",
    # and whether trnAmt already carries a sign or needs flipping) is
    # reconstructed from a research summary, not verified against real
    # data — check the first live fetch's signs against the CAL
    # app/statement before trusting totals.
    amount = float(raw["trnAmt"])
    is_credit_type = raw.get("trnTypeCode") in _CREDIT_TYPE_CODES
    return amount if is_credit_type else -amount


_DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y")


def _parse_cal_date(value) -> date:
    if isinstance(value, (int, float)):
        # NOTE: guessing epoch milliseconds, a common JS API convention —
        # unverified against a real response.
        return datetime.fromtimestamp(value / 1000).date()

    text = str(value)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text[:len(fmt) + 2], fmt).date()
        except ValueError:
            continue

    raise CalScraperError(f"Unrecognized CAL date format: {value!r}")
