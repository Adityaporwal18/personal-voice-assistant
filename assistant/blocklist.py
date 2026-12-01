"""The payment blocklist.

The assistant has no function that can pay, and it must not open banking, UPI
or wallet apps and sites. This list is checked in code by the safety gate. No
setting, mode or AI reply can switch it off.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

BLOCK_REASON = "Payments, banking and UPI are blocked. I cannot do that."

# App names (lowercase). Matched as whole words inside the app name.
BLOCKED_APPS = [
    "google pay", "gpay", "phonepe", "paytm", "bhim", "amazon pay", "paypal", "cred",
    "mobikwik", "freecharge", "razorpay", "payzapp", "wallet", "apple pay", "venmo",
    "cash app", "wise", "revolut", "stripe", "payoneer", "western union",
    "yono", "sbi", "hdfc", "icici", "imobile", "axis mobile", "axis bank", "kotak",
    "pnb", "bank of baroda", "bob world", "canara", "union bank", "idfc", "indusind",
    "yes bank", "federal bank", "au bank", "netbanking", "net banking", "upi",
    "zerodha", "kite", "groww", "upstox", "angel one", "coinbase", "binance", "wazirx",
    "coindcx",
]

# Sites. A match on the domain or any parent domain blocks the address.
BLOCKED_DOMAINS = [
    "pay.google.com", "payments.google.com", "wallet.google.com", "phonepe.com",
    "paytm.com", "paytmbank.com", "bhimupi.org.in", "npci.org.in", "pay.amazon.in",
    "pay.amazon.com", "paypal.com", "paypal.me", "cred.club", "mobikwik.com",
    "freecharge.in", "razorpay.com", "billdesk.com", "ccavenue.com", "payu.in",
    "instamojo.com", "cashfree.com", "stripe.com", "venmo.com", "cash.app", "wise.com",
    "revolut.com", "payoneer.com", "westernunion.com",
    "onlinesbi.sbi", "onlinesbi.com", "sbi.co.in", "yonobusiness.sbi", "hdfcbank.com",
    "icicibank.com", "axisbank.com", "kotak.com", "kotak811.com", "pnbindia.in",
    "netpnb.com", "bankofbaroda.in", "canarabank.com", "unionbankofindia.co.in",
    "idfcfirstbank.com", "indusind.com", "yesbank.in", "federalbank.co.in", "aubank.in",
    "zerodha.com", "groww.in", "upstox.com", "angelone.in", "coinbase.com",
    "binance.com", "wazirx.com", "coindcx.com",
]

# Whole words inside an address that mean "this page takes money".
# (Whole words only, so "upi" does not block a page about "Cupid".)
BLOCKED_URL_WORDS = {
    "netbanking", "internetbanking", "ebanking", "checkout", "payment", "payments",
    "pay", "upi", "wallet", "placeorder", "buynow", "billpay", "recharge",
    "fundtransfer", "sendmoney",
}

# Only normal web addresses may be opened. This also stops "upi://" and app links.
ALLOWED_SCHEMES = {"http", "https"}

_SCHEME = re.compile(r"\b([a-z][a-z0-9+.-]{1,20})://", re.IGNORECASE)


def app_blocked(name: str) -> bool:
    text = " " + re.sub(r"[^a-z0-9]+", " ", name.lower()).strip() + " "
    return any(f" {blocked} " in text for blocked in BLOCKED_APPS)


def url_blocked(url: str) -> bool:
    """True when a web address is a payment or banking page, or not a web page at all."""
    parsed = urlparse(url if "://" in url else "https://" + url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return True
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not host:
        return True
    for domain in BLOCKED_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True
    rest = (host + " " + parsed.path + " " + parsed.query).lower()
    words = set(re.split(r"[^a-z0-9]+", rest))
    return bool(words & BLOCKED_URL_WORDS)


def text_has_blocked_link(text: str) -> bool:
    """True when free text carries a non-web link such as upi://pay or paytm://."""
    return any(m.group(1).lower() not in ALLOWED_SCHEMES for m in _SCHEME.finditer(text))


def check(action_name: str, args: dict) -> str | None:
    """Return a reason if this action must be blocked, or None if it may go on."""
    for key, value in args.items():
        if not isinstance(value, str):
            continue
        if text_has_blocked_link(value):
            return BLOCK_REASON
        if key == "app" and app_blocked(value):
            return BLOCK_REASON
        if key in ("site", "url") and _site_blocked(value):
            return BLOCK_REASON
    return None


_ANY_SCHEME = re.compile(r"^\s*([a-z][a-z0-9+.-]*):", re.IGNORECASE)


def _site_blocked(site: str) -> bool:
    # A site can be given as a name ("paytm") or as an address.
    if app_blocked(site):
        return True
    # Anything like "javascript:" or "file:" is not a web page.
    scheme = _ANY_SCHEME.match(site)
    if scheme and scheme.group(1).lower() not in ALLOWED_SCHEMES:
        return True
    looks_like_address = "." in site or "://" in site
    return looks_like_address and url_blocked(site)
