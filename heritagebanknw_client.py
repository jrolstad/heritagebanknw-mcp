import asyncio
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode

from playwright.async_api import async_playwright, Page

BASE_URL = "https://www.heritagebanknw.com"
HOME_URL = f"{BASE_URL}/dbank/live/"
ACCOUNTS_API = f"{BASE_URL}/nxg-olb-bff/live/ui/v1/accounts"
TRANSACTIONS_API = f"{BASE_URL}/nxg-olb-bff/live/ui/v1/accounts/{{account_id}}/transactions"

_AUTH_URL_PATTERNS = ("login", "auth", "mfa", "otp", "verify", "challenge", "2fa", "passcode", "delivery")
CACHE_TTL_SECONDS = 30 * 60  # 30 minutes

# In-memory cache
_cache: dict = {
    "accounts": None,           # list[dict]
    "transactions": {},         # account_id -> list[dict]
    "fetched_at": None,         # datetime (UTC)
}
_lock = asyncio.Lock()


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _cache_valid() -> bool:
    if _cache["fetched_at"] is None:
        return False
    age = (datetime.now(timezone.utc) - _cache["fetched_at"]).total_seconds()
    return age < CACHE_TTL_SECONDS


async def _is_logged_in(page: Page, wait_ms: int = 4000) -> bool:
    url = page.url.lower()
    if any(pat in url for pat in _AUTH_URL_PATTERNS):
        return False
    try:
        await page.wait_for_selector('input[type="password"]', timeout=wait_ms)
        return False
    except Exception:
        return True


async def _select_mfa_method(page: Page, method: str) -> None:
    method_labels = {
        "sms": ["Text Message", "SMS", "Text", "Mobile"],
        "email": ["Email", "E-mail"],
        "voice": ["Voice", "Phone Call", "Call"],
    }
    labels = method_labels.get(method.lower(), ["Text Message", "SMS"])

    for label in labels:
        for selector in (
            f'button:has-text("{label}")',
            f'a:has-text("{label}")',
            f'label:has-text("{label}")',
            f'input[value*="{label}"]',
            f'[class*="method"]:has-text("{label}")',
        ):
            try:
                element = await page.query_selector(selector)
                if element:
                    await element.click(timeout=3000)
                    _log(f"[heritagebanknw] Selected 2FA method: {label}")
                    return
            except Exception:
                continue

    _log(f"[heritagebanknw] Could not auto-select 2FA method '{method}'. Please select manually.")


async def _login(page: Page) -> None:
    username = os.environ["HERITAGEBANKNW_USERNAME"]
    password = os.environ["HERITAGEBANKNW_PASSWORD"]
    mfa_method = os.environ.get("HERITAGEBANKNW_2FA_METHOD", "sms")

    await page.goto(HOME_URL)
    await page.wait_for_load_state("networkidle")

    if await _is_logged_in(page):
        return

    await page.wait_for_selector('input[type="password"]', timeout=15000)

    for selector in (
        'input[id*="loginId"]',
        'input[name*="loginId"]',
        'input[id*="username"]',
        'input[name*="username"]',
        'input[id*="user"]',
        'input[placeholder*="sername"]',
        'input[type="text"]',
    ):
        try:
            await page.fill(selector, username, timeout=2000)
            break
        except Exception:
            continue

    await page.fill('input[type="password"]', password)

    for selector in (
        'button[type="submit"]',
        'button:has-text("Login")',
        'button:has-text("Sign In")',
        'input[type="submit"]',
    ):
        try:
            await page.click(selector, timeout=2000)
            break
        except Exception:
            continue

    await page.wait_for_load_state("networkidle")

    if await _is_logged_in(page):
        return

    await _select_mfa_method(page, mfa_method)
    await page.wait_for_load_state("networkidle")

    if not await _is_logged_in(page):
        _log("[heritagebanknw] 2FA code sent — enter it in the browser window.")
        while not page.is_closed() and not await _is_logged_in(page, wait_ms=500):
            await asyncio.sleep(1)
        if not page.is_closed():
            await page.wait_for_load_state("networkidle")


async def _fetch_json(page: Page, url: str):
    return await page.evaluate("""
        async (apiUrl) => {
            const resp = await fetch(apiUrl, {
                headers: { 'channel': 'web', 'accept': 'application/json, text/plain, */*' }
            });
            if (!resp.ok) return null;
            return resp.json();
        }
    """, url)


async def _refresh_cache() -> None:
    """Open browser, login, fetch all accounts + transactions, populate cache, close browser."""
    _log("[heritagebanknw] Refreshing cache...")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        try:
            await _login(page)

            # Fetch accounts
            raw_accounts = await _fetch_json(page, ACCOUNTS_API) or []
            accounts = []
            for item in raw_accounts:
                accounts.append({
                    "id": item.get("id"),
                    "name": item.get("nickname") or item.get("description"),
                    "account_number": item.get("displayAccountNumber"),
                    "account_type": item.get("accountType"),
                    "current_balance": item.get("currentBalance"),
                    "available_balance": item.get("availableBalance"),
                    "ytd_interest": item.get("interestYearToDate"),
                })

            # Fetch transactions for every account (last 30 days)
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=30)
            params = urlencode({
                "includeTnum": "true",
                "startDate": start.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                "endDate": end.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                "top": 200,
                "skip": 0,
            })
            transactions: dict = {}
            for acct in accounts:
                url = f"{TRANSACTIONS_API.format(account_id=acct['id'])}?{params}"
                raw_txns = await _fetch_json(page, url) or {}
                transactions[acct["id"]] = [
                    {
                        "date": t.get("effectiveDate") or t.get("transactionDate", "")[:10],
                        "description": t.get("description"),
                        "amount": t.get("amount"),
                        "balance": t.get("ledgerBalance"),
                        "type": t.get("transactionType"),
                    }
                    for t in raw_txns.get("transactions", [])
                ]

            _cache["accounts"] = accounts
            _cache["transactions"] = transactions
            _cache["fetched_at"] = datetime.now(timezone.utc)
            _log(f"[heritagebanknw] Cache populated: {len(accounts)} accounts.")
        except Exception as e:
            _log(f"[heritagebanknw] ERROR during cache refresh: {e}\n{traceback.format_exc()}")
            raise
        finally:
            await browser.close()


async def _ensure_cache() -> None:
    async with _lock:
        if not _cache_valid():
            await _refresh_cache()


async def get_accounts() -> list[dict]:
    await _ensure_cache()
    return _cache["accounts"] or []


async def get_balance(account_id: str) -> Optional[dict]:
    await _ensure_cache()
    for acct in (_cache["accounts"] or []):
        if acct.get("id") == account_id:
            return acct
    return None


async def get_transactions(account_id: str, days: int = 30) -> list[dict]:
    await _ensure_cache()
    return _cache["transactions"].get(account_id, [])
