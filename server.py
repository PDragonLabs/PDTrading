#!/usr/bin/env python3
"""PDragonLabs Trading Desk local helper (Python 3 stdlib only).

Serves the desk UI and proxies live market data plus an optional AI
and order-ticket helper. Optional official Robinhood Crypto API is OFF by default
and fully gated (see README). Paper is the default. No unofficial stock endpoints.
Optional research helpers: official SEC EDGAR JSON APIs (set SEC_USER_AGENT to your app name + contact email),
Yahoo predefined screeners for stock movers, Binance Vision for crypto movers, and CoinGecko basics.

Usage:
    python3 server.py
    python3 server.py --port 8787
    PORT=8787 python3 server.py

Then open http://127.0.0.1:8787/
"""
from __future__ import annotations

import argparse
import os
import re
import json
import ssl
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
import http.client
from http.cookiejar import CookieJar
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote as urllib_quote, unquote, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from research_server import handle_sec_filings, handle_sec_facts, handle_crypto_info, handle_movers, research_health

ROOT = Path(__file__).resolve().parent
TICKETS_DIR = ROOT / "tickets"
DEFAULT_PORT = 8787
YAHOO_INTERVALS = {
    "1m": ("1m", "7d"),
    "5m": ("5m", "60d"),
    "15m": ("15m", "60d"),
    "1h": ("1h", "1mo"),
    "60m": ("60m", "1mo"),
    "1d": ("1d", "6mo"),
    "1wk": ("1wk", "2y"),
    "1w": ("1wk", "2y"),
}
BINANCE_INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d", "1w"}
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=6mo&crumb={crumb}"
YAHOO_CRUMB = "https://query1.finance.yahoo.com/v1/test/getcrumb"
YAHOO_FC = "https://fc.yahoo.com"
NASDAQ_HIST = (
    "https://api.nasdaq.com/api/quote/{symbol}/historical"
    "?assetclass={asset}&fromdate={frm}&todate={to}&limit=200"
)
ETF_SET = {
    "SPY", "QQQ", "IWM", "DIA", "VTI", "VOO", "IVV", "VEA", "VWO", "IEMG",
    "GLD", "SLV", "TLT", "HYG", "EFA", "XLF", "XLE", "XLK", "XLV", "ARKK",
}
BINANCE_TICKERS = "https://data-api.binance.vision/api/v3/ticker/24hr"
BINANCE_KLINES = (
    "https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval=1d&limit=80"
)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
CTX = ssl.create_default_context()
CACHE_LOCK = threading.Lock()
CACHE: dict[str, tuple[float, Any]] = {}
CACHE_TTL = 45.0
_YAHOO_LOCK = threading.RLock()
_YAHOO_OPENER = None
_YAHOO_CRUMB = None


def _now_iso() -> str:
    # America/Chicago, with fallback if tzdata is missing
    try:
        from zoneinfo import ZoneInfo

        return time.strftime("%Y-%m-%dT%H:%M:%S%z") and __import__(
            "datetime"
        ).datetime.now(ZoneInfo("America/Chicago")).isoformat(timespec="seconds")
    except Exception:
        return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _headers(accept: str = "application/json,text/plain,*/*") -> dict[str, str]:
    return {
        "User-Agent": UA,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }


def http_get_json(url: str, timeout: float = 20.0) -> Any:
    req = Request(url, headers=_headers())
    with urlopen(req, timeout=timeout, context=CTX) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8"))


def yahoo_opener():
    global _YAHOO_OPENER, _YAHOO_CRUMB
    with _YAHOO_LOCK:
        if _YAHOO_OPENER is None:
            jar = CookieJar()
            _YAHOO_OPENER = build_opener(HTTPCookieProcessor(jar))
        return _YAHOO_OPENER


def yahoo_crumb(force: bool = False) -> str:
    global _YAHOO_CRUMB
    with _YAHOO_LOCK:
        if _YAHOO_CRUMB and not force:
            return _YAHOO_CRUMB
        opener = yahoo_opener()
        try:
            opener.open(Request(YAHOO_FC, headers=_headers()), timeout=15)
        except Exception:
            pass
        with opener.open(Request(YAHOO_CRUMB, headers=_headers("text/plain,*/*")), timeout=15) as resp:
            _YAHOO_CRUMB = resp.read().decode("utf-8", "replace").strip()
        if not _YAHOO_CRUMB:
            raise RuntimeError("Yahoo did not return a crumb")
        return _YAHOO_CRUMB


def cache_get(key: str):
    with CACHE_LOCK:
        hit = CACHE.get(key)
        if not hit:
            return None
        ts, val = hit
        if time.time() - ts > CACHE_TTL:
            return None
        return val


def cache_set(key: str, val: Any) -> None:
    with CACHE_LOCK:
        CACHE[key] = (time.time(), val)


def yahoo_symbol(sym: str) -> str:
    s = (sym or "").strip().upper().replace(" ", "")
    return s.replace(".", "-")


def fetch_yahoo(symbol: str, retry: bool = True) -> dict[str, Any]:
    ysym = yahoo_symbol(symbol)
    if not ysym or len(ysym) > 16:
        return {"symbol": symbol, "error": "Invalid symbol", "candles": []}
    cached = cache_get("yahoo:" + ysym)
    if cached is not None:
        return cached
    try:
        crumb = yahoo_crumb()
        opener = yahoo_opener()
        url = YAHOO_CHART.format(symbol=ysym, crumb=urllib_quote(crumb))
        req = Request(url, headers=_headers())
        with opener.open(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        err = (data.get("chart") or {}).get("error")
        results = (data.get("chart") or {}).get("result") or []
        if err:
            out = {
                "symbol": symbol,
                "error": err.get("description") or err.get("code") or str(err),
                "candles": [],
            }
            return out
        if not results:
            return {"symbol": symbol, "error": "No chart result from Yahoo", "candles": []}
        r = results[0]
        meta = r.get("meta") or {}
        ts = r.get("timestamp") or []
        quote = ((r.get("indicators") or {}).get("quote") or [{}])[0]
        opens, highs, lows, closes, vols = (
            quote.get("open") or [],
            quote.get("high") or [],
            quote.get("low") or [],
            quote.get("close") or [],
            quote.get("volume") or [],
        )
        candles = []
        for i, t in enumerate(ts):
            o, h, l, c = (
                _num(opens[i] if i < len(opens) else None),
                _num(highs[i] if i < len(highs) else None),
                _num(lows[i] if i < len(lows) else None),
                _num(closes[i] if i < len(closes) else None),
            )
            if not all(x is not None for x in (o, h, l, c)):
                continue
            v = _num(vols[i] if i < len(vols) else 0) or 0
            candles.append({"t": int(t) * 1000, "o": o, "h": h, "l": l, "c": c, "v": v})
        last = _num(meta.get("regularMarketPrice"))
        if last is None and candles:
            last = candles[-1]["c"]
        out = {
            "symbol": symbol,
            "yahooSymbol": ysym,
            "currency": meta.get("currency") or "USD",
            "exchange": meta.get("exchangeName") or "",
            "last": last,
            "candles": candles,
            "source": "Yahoo Finance",
            "error": None if candles else "Yahoo returned no usable bars",
        }
        if candles:
            cache_set("yahoo:" + ysym, out)
        return out
    except HTTPError as e:
        if e.code in (401, 403, 429) and retry:
            yahoo_crumb(force=True)
            time.sleep(0.4)
            return fetch_yahoo(symbol, retry=False)
        return {"symbol": symbol, "error": f"Yahoo HTTP {e.code}", "candles": []}
    except URLError as e:
        return {"symbol": symbol, "error": f"Yahoo network error: {e.reason}", "candles": []}
    except Exception as e:
        return {"symbol": symbol, "error": f"Yahoo parse error: {e}", "candles": []}


def _parse_nasdaq_px(val) -> float | None:
    if val is None:
        return None
    s = str(val).replace("$", "").replace(",", "").strip()
    return _num(s)


def fetch_nasdaq(symbol: str) -> dict[str, Any]:
    raw = (symbol or "").strip().upper()
    nasdaq_sym = raw.replace("-", "/").replace(".", "/")
    asset = "etf" if raw in ETF_SET else "stocks"
    cached = cache_get("nasdaq:" + nasdaq_sym + ":" + asset)
    if cached is not None:
        return cached
    today = date.today()
    frm = (today - timedelta(days=200)).isoformat()
    to = today.isoformat()
    url = NASDAQ_HIST.format(symbol=nasdaq_sym, asset=asset, frm=frm, to=to)
    try:
        data = http_get_json(url)
        rows = ((((data.get("data") or {}).get("tradesTable") or {}).get("rows")) or [])
        if not rows:
            msg = ((data.get("status") or {}).get("bCodeMessage") or [{}])
            err = (msg[0].get("errorMessage") if msg else None) or "Nasdaq returned no rows"
            return {"symbol": symbol, "error": err, "candles": []}
        candles = []
        for row in reversed(rows):  # API is newest-first
            from datetime import datetime as _dt

            try:
                dt = _dt.strptime(row.get("date") or "", "%m/%d/%Y")
                t = int(dt.timestamp() * 1000)
            except Exception:
                continue
            o, h, l, c = (
                _parse_nasdaq_px(row.get("open")),
                _parse_nasdaq_px(row.get("high")),
                _parse_nasdaq_px(row.get("low")),
                _parse_nasdaq_px(row.get("close")),
            )
            if not all(x is not None for x in (o, h, l, c)):
                continue
            vol_s = str(row.get("volume") or "0").replace(",", "")
            v = _num(vol_s) or 0
            candles.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v})
        last = candles[-1]["c"] if candles else None
        out = {
            "symbol": symbol,
            "currency": "USD",
            "exchange": "Nasdaq",
            "last": last,
            "candles": candles,
            "source": "Nasdaq",
            "error": None if candles else "Nasdaq returned no usable bars",
        }
        if candles:
            cache_set("nasdaq:" + nasdaq_sym + ":" + asset, out)
        return out
    except HTTPError as e:
        return {"symbol": symbol, "error": f"Nasdaq HTTP {e.code}", "candles": []}
    except Exception as e:
        return {"symbol": symbol, "error": f"Nasdaq error: {e}", "candles": []}


def fetch_stock(symbol: str) -> dict[str, Any]:
    row = fetch_yahoo(symbol)
    if row.get("candles"):
        return row
    fb = fetch_nasdaq(symbol)
    if fb.get("candles"):
        fb["fallbackFrom"] = row.get("error") or "Yahoo failed"
        return fb
    # prefer the more specific error
    err = " / ".join(x for x in [row.get("error"), fb.get("error")] if x)
    return {"symbol": symbol, "error": err or "No stock data", "candles": []}


def _num(x):
    try:
        if x is None:
            return None
        n = float(x)
        if n != n:  # NaN
            return None
        return n
    except (TypeError, ValueError):
        return None


def fetch_binance_tickers() -> Any:
    cached = cache_get("bv:tickers")
    if cached is not None:
        return cached
    data = http_get_json(BINANCE_TICKERS)
    cache_set("bv:tickers", data)
    return data


def fetch_binance_klines(symbol: str, interval: str = "1d") -> dict[str, Any]:
    sym = (symbol or "").strip().upper()
    interval = (interval or "1d").lower()
    if interval not in BINANCE_INTERVALS:
        return {"symbol": sym, "error": f"Unsupported crypto interval: {interval}", "candles": []}
    cached = cache_get("bv:k:" + sym + ":" + interval)
    if cached is not None:
        return cached
    try:
        data = http_get_json(
            "https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit=80".format(
                symbol=sym, interval=interval
            )
        )
        if not isinstance(data, list) or not data:
            out = {"symbol": sym, "error": "No klines from Binance Vision", "candles": []}
            cache_set("bv:k:" + sym + ":" + interval, out)
            return out
        candles = []
        for row in data:
            candles.append(
                {
                    "t": int(row[0]),
                    "o": float(row[1]),
                    "h": float(row[2]),
                    "l": float(row[3]),
                    "c": float(row[4]),
                    "v": float(row[5]),
                }
            )
        out = {
            "symbol": sym,
            "last": candles[-1]["c"] if candles else None,
            "candles": candles,
            "error": None,
        }
        cache_set("bv:k:" + sym + ":" + interval, out)
        return out
    except HTTPError as e:
        return {"symbol": sym, "error": f"Binance Vision HTTP {e.code}", "candles": []}
    except Exception as e:
        return {"symbol": sym, "error": f"Binance Vision error: {e}", "candles": []}



def redact(text: str) -> str:
    if not text:
        return text
    text = re.sub(r"(?i)(bearer\s+)[^\s,]+", r"\1[REDACTED]", text)
    text = re.sub(r'(?i)("apiKey"\s*:\s*")[^"]*"', r'\1[REDACTED]"', text)
    text = re.sub(r'(?i)("api_key"\s*:\s*")[^"]*"', r'\1[REDACTED]"', text)
    text = re.sub(r'(?i)(xai-[A-Za-z0-9_-]+)', "[REDACTED]", text)
    return text


def strip_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k.lower() in {"apikey", "api_key", "authorization", "key", "token", "secret", "password"}:
                continue
            out[k] = strip_secrets(v)
        return out
    if isinstance(obj, list):
        return [strip_secrets(v) for v in obj]
    return obj


def ai_join_url(base: str, path: str) -> str:
    base = (base or "").strip().rstrip("/")
    path = "/" + (path or "").lstrip("/")
    if base.endswith(path):
        return base
    # If the caller already passed a full chat/completions URL, keep it.
    if path == "/chat/completions" and base.endswith("/chat/completions"):
        return base
    return base + path


def ai_candidate_bases(base: str) -> list[str]:
    b = (base or "").strip().rstrip("/")
    out = [b] if b else []
    if b.endswith("/v1"):
        alt = b[:-3].rstrip("/")
        if alt and alt not in out:
            out.append(alt)
    elif b and not b.endswith("/chat/completions"):
        alt = b + "/v1"
        if alt not in out:
            out.append(alt)
    return out or [b]


def ai_open_upstream(method: str, url: str, data: bytes | None, headers: dict[str, str], timeout: float):
    u = urlparse(url)
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    if (u.scheme or "http") == "https":
        conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=CTX)
    else:
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    conn.request(method, path, body=data, headers=headers)
    return conn, conn.getresponse()



def guess_asset_class(symbol: str, asset: str | None) -> str:
    a = (asset or "").strip().lower()
    if a in {"crypto", "coin", "fx"}:
        return "crypto"
    if a in {"equity", "stock", "stocks"}:
        return "equity"
    if a in {"etf"}:
        return "etf"
    s = (symbol or "").strip().upper()
    if s.endswith("USDT") or s.endswith("USD") and len(s) > 6:
        if s.endswith("USDT"):
            return "crypto"
    return "equity"


def fetch_candles(symbol: str, interval: str, asset_class: str) -> dict[str, Any]:
    interval = (interval or "1d").strip()
    asset_class = guess_asset_class(symbol, asset_class)
    if asset_class == "crypto":
        row = fetch_binance_klines(symbol, interval=interval if interval in BINANCE_INTERVALS else "")
        if interval not in BINANCE_INTERVALS:
            row = {"symbol": symbol, "error": f"Unsupported crypto interval: {interval}", "candles": []}
        row["assetClass"] = "crypto"
        row["interval"] = interval
        if row.get("candles") and not row.get("source"):
            row["source"] = "Binance Vision"
        return row
    # stocks / etf via Yahoo then Nasdaq (daily only for nasdaq fallback)
    yint, yrange = YAHOO_INTERVALS.get(interval.lower(), (None, None))
    if not yint:
        return {
            "symbol": symbol,
            "assetClass": asset_class,
            "interval": interval,
            "error": f"Unsupported stock interval: {interval}",
            "candles": [],
        }
    # temporarily use chart URL with interval
    global YAHOO_CHART
    prev = YAHOO_CHART
    YAHOO_CHART = (
        "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        f"?interval={yint}&range={yrange}&crumb={{crumb}}"
    )
    try:
        # bust cache key by using a unique cache prefix via symbol tweak? fetch_yahoo caches as yahoo:SYM
        # Clear that key for non-default intervals by using cache namespace:
        key = f"yahoo:{yahoo_symbol(symbol)}:{yint}:{yrange}"
        cached = cache_get(key)
        if cached is not None:
            row = cached
        else:
            # disable default cache in fetch_yahoo by popping after? Simpler: call fetch_yahoo
            # but it caches as yahoo:SYM only. For non-1d, evict after if wrong.
            row = fetch_yahoo(symbol)
            if row.get("candles"):
                cache_set(key, row)
    finally:
        YAHOO_CHART = prev
    if row.get("candles"):
        row["assetClass"] = asset_class
        row["interval"] = interval
        return row
    if interval.lower() in {"1d", "1wk", "1w"}:
        fb = fetch_nasdaq(symbol)
        if fb.get("candles"):
            fb["fallbackFrom"] = row.get("error") or "Yahoo failed"
            fb["assetClass"] = asset_class
            fb["interval"] = interval
            return fb
    row["assetClass"] = asset_class
    row["interval"] = interval
    return row


# ---- Robinhood Crypto Trading API (official, server-side signing only) ----
# Docs: https://docs.robinhood.com/crypto/trading/
# message = f"{api_key}{timestamp}{path}{METHOD}{body}"  body omitted if empty
# Sign with Ed25519 over the exact bytes transmitted (JSON for real calls).
# The published doc example signs Python's dict repr; see test_rh_sign for that vector.

APP_VERSION = "1.9.8"
RH_CONFIRM_PHRASE = "ENABLE LIVE"
RH_DOC_BASE = "https://trading.robinhood.com"

def _load_dotenv_file(path: Path) -> None:
    if not path.is_file():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


_load_dotenv_file(ROOT / "robinhood.env")


def _rh_ed25519_sign(seed: bytes, message: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return Ed25519PrivateKey.from_private_bytes(seed).sign(message)
    except ImportError:
        pass
    try:
        import nacl.signing  # type: ignore

        return nacl.signing.SigningKey(seed).sign(message).signature
    except ImportError:
        raise RuntimeError(
            "Ed25519 signing requires the 'cryptography' or 'PyNaCl' package. "
            "Install one with: pip install cryptography"
        )


def rh_sign_message(api_key: str, timestamp: str, path: str, method: str, body: str, seed_b64: str) -> str:
    import base64

    seed = base64.b64decode(seed_b64)
    if len(seed) != 32:
        raise ValueError("RH_PRIVATE_KEY_B64 must decode to a 32-byte Ed25519 seed")
    body = body or ""
    msg = f"{api_key}{timestamp}{path}{method.upper()}{body}".encode("utf-8")
    sig = _rh_ed25519_sign(seed, msg)
    return base64.b64encode(sig).decode("ascii")


def rh_signer_available() -> bool:
    try:
        _rh_ed25519_sign(b"\x00" * 32, b"ping")
        return True
    except Exception:
        return False


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _rh_allowed_symbols() -> list[str]:
    raw = os.environ.get("RH_ALLOWED_SYMBOLS") or ""
    return [s.strip().upper() for s in raw.replace(";", ",").split(",") if s.strip()]


class RobinhoodGate:
    """In-process gate state. Live never starts on unless env + unlock + phrase + switch."""

    def __init__(self) -> None:
        import secrets

        self.unlock_code = secrets.token_hex(4)
        self.unlocked = False
        self.killed = False
        self.orders_day = ""
        self.orders_today = 0

    def creds(self) -> tuple[str, str]:
        return (os.environ.get("RH_API_KEY") or "").strip(), (os.environ.get("RH_PRIVATE_KEY_B64") or "").strip()

    def has_creds(self) -> bool:
        k, s = self.creds()
        return bool(k and s)

    def live_env(self) -> bool:
        return _parse_bool_env("RH_LIVE_ENABLED", False)

    def limit_only(self) -> bool:
        return _parse_bool_env("RH_LIMIT_ONLY", True)

    def max_notional(self) -> float:
        try:
            return max(0.0, float(os.environ.get("RH_MAX_NOTIONAL") or "25"))
        except ValueError:
            return 25.0

    def max_orders_per_day(self) -> int:
        try:
            return max(0, int(os.environ.get("RH_MAX_ORDERS_PER_DAY") or "3"))
        except ValueError:
            return 3

    def base_url(self) -> str:
        return (os.environ.get("RH_BASE_URL") or RH_DOC_BASE).rstrip("/")

    def public_status(self) -> dict[str, Any]:
        import urllib.parse

        host = urllib.parse.urlparse(self.base_url()).hostname or ""
        return {
            "ok": True,
            "version": APP_VERSION,
            "runtime": "python",
            "liveEnabledEnv": self.live_env(),
            "credentialsPresent": self.has_creds(),
            "signerAvailable": rh_signer_available(),
            "unlocked": self.unlocked,
            "killed": self.killed,
            "readOnlyAvailable": self.has_creds() and rh_signer_available() and not self.killed,
            "ordersAllowed": False,  # filled below
            "limitOnly": self.limit_only(),
            "maxNotional": self.max_notional(),
            "maxOrdersPerDay": self.max_orders_per_day(),
            "ordersToday": self.orders_today if self.orders_day == _today() else 0,
            "allowedSymbols": _rh_allowed_symbols(),
            "stocksSupported": False,
            "stocksNote": (
                "Robinhood has no official public stock-trading API. "
                "Stocks stay paper / ticket-export only. This adapter uses only the official Crypto Trading API."
            ),
            "baseHost": host,
            "usingOfficialHost": host == "trading.robinhood.com",
        }

    def fill_orders_allowed(self, st: dict[str, Any], client: dict[str, Any] | None = None) -> dict[str, Any]:
        reasons = self.order_block_reasons(client or {})
        st["ordersAllowed"] = len(reasons) == 0
        st["orderBlockReasons"] = reasons
        return st

    def bump_order_count(self) -> None:
        day = _today()
        if self.orders_day != day:
            self.orders_day = day
            self.orders_today = 0
        self.orders_today += 1

    def today_count(self) -> int:
        day = _today()
        if self.orders_day != day:
            self.orders_day = day
            self.orders_today = 0
        return self.orders_today

    def order_block_reasons(self, client: dict[str, Any]) -> list[str]:
        reasons = []
        if self.killed:
            reasons.append("Kill switch is on. Restart the helper to clear it after you intend to trade again.")
        if not self.live_env():
            reasons.append("RH_LIVE_ENABLED is not set to 1 on the helper (default is off).")
        if not self.has_creds():
            reasons.append("RH_API_KEY / RH_PRIVATE_KEY_B64 are not set (env or robinhood.env).")
        if not rh_signer_available():
            reasons.append("No Ed25519 backend (install cryptography or PyNaCl).")
        if not self.unlocked:
            reasons.append("Session unlock code has not been accepted.")
        if not client.get("liveSwitch"):
            reasons.append("UI live switch is off.")
        phrase = str(client.get("confirmPhrase") or "").strip()
        if phrase != RH_CONFIRM_PHRASE:
            reasons.append("Confirmation phrase must be exactly ENABLE LIVE.")
        if not client.get("confirmOrder"):
            reasons.append("Per-order confirmation is required.")
        allowed = _rh_allowed_symbols()
        if not allowed:
            reasons.append("RH_ALLOWED_SYMBOLS is empty — no live symbols are permitted.")
        if self.max_notional() <= 0:
            reasons.append("RH_MAX_NOTIONAL is 0.")
        if self.today_count() >= self.max_orders_per_day():
            reasons.append("Daily live order cap reached.")
        return reasons


def _today() -> str:
    return date.today().isoformat()


RH = RobinhoodGate()


def rh_build_headers(method: str, path: str, body: str, timestamp: str | None = None) -> dict[str, str]:
    api_key, seed = RH.creds()
    if not api_key or not seed:
        raise RuntimeError("Robinhood credentials are not configured.")
    ts = timestamp if timestamp is not None else str(int(time.time()))
    sig = rh_sign_message(api_key, ts, path, method, body or "", seed)
    return {
        "x-api-key": api_key,
        "x-timestamp": ts,
        "x-signature": sig,
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }


def rh_forward(method: str, path: str, body: str | None = None, timeout: int = 20) -> tuple[int, dict[str, Any] | str]:
    """Sign and send to RH_BASE_URL. Never used unless caller already gated."""
    url = RH.base_url() + path
    payload = body or ""
    headers = rh_build_headers(method, path, payload)
    req = Request(url, data=payload.encode("utf-8") if method.upper() not in {"GET", "HEAD"} and payload else None, method=method.upper(), headers=headers)
    try:
        with urlopen(req, timeout=timeout, context=CTX) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return resp.status, raw
    except HTTPError as e:
        raw = e.read().decode("utf-8", "replace") if e.fp else ""
        try:
            return e.code, json.loads(raw) if raw else {"error": str(e)}
        except json.JSONDecodeError:
            return e.code, raw or str(e)
    except URLError as e:
        return 502, {"ok": False, "error": "Upstream error (not sending details that might include secrets)."}


def _rh_safe_order_body(data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Validate a crypto order payload. Stocks are rejected. Default limit-only."""
    asset = str(data.get("assetClass") or data.get("asset") or "crypto").lower()
    if asset in {"equity", "stock", "stocks"}:
        return None, "Stocks are not available on the official Robinhood Crypto Trading API. Use paper / ticket export."
    symbol = str(data.get("symbol") or "").upper().replace("/", "-").replace("USDT", "-USD")
    if "-" not in symbol and symbol.endswith("USD"):
        pass
    if re.fullmatch(r"[A-Z]{2,10}", symbol):
        symbol = symbol + "-USD"
    if not re.fullmatch(r"[A-Z0-9]{2,10}-USD", symbol):
        return None, "Symbol must look like BTC-USD."
    allowed = _rh_allowed_symbols()
    if allowed and symbol not in allowed:
        return None, f"{symbol} is not in RH_ALLOWED_SYMBOLS."
    side = str(data.get("side") or "").lower()
    if side not in {"buy", "sell"}:
        return None, "side must be buy or sell."
    typ = str(data.get("type") or data.get("orderType") or "limit").lower()
    if typ not in {"limit", "market", "stop_limit", "stop_loss"}:
        return None, "Unsupported order type."
    if RH.limit_only() and typ != "limit":
        return None, "This helper is configured for limit orders only (RH_LIMIT_ONLY)."
    client_order_id = str(data.get("client_order_id") or data.get("clientOrderId") or "").strip()
    if not client_order_id:
        import uuid

        client_order_id = str(uuid.uuid4())
    qty = data.get("asset_quantity") or data.get("qty") or data.get("quantity")
    quote = data.get("quote_amount") or data.get("notional") or data.get("usd")
    limit_price = data.get("limit_price") or data.get("limitPrice") or data.get("price")
    body: dict[str, Any] = {
        "client_order_id": client_order_id,
        "side": side,
        "type": typ,
        "symbol": symbol,
    }
    notional = None
    try:
        if typ == "market":
            cfg: dict[str, Any] = {}
            if qty is not None:
                cfg["asset_quantity"] = str(qty)
            if quote is not None:
                cfg["quote_amount"] = str(quote)
            if not cfg:
                return None, "Market orders need asset_quantity or quote_amount."
            body["market_order_config"] = cfg
            if quote is not None:
                notional = float(quote)
        else:
            cfg = {}
            if qty is not None:
                cfg["asset_quantity"] = str(qty)
            if quote is not None:
                cfg["quote_amount"] = str(quote)
            if limit_price is None:
                return None, "Limit orders need a limit_price."
            cfg["limit_price"] = str(limit_price)
            if typ == "limit":
                body["limit_order_config"] = cfg
            elif typ == "stop_limit":
                stop = data.get("stop_price") or data.get("stopPrice")
                if stop is None:
                    return None, "stop_limit needs stop_price."
                cfg["stop_price"] = str(stop)
                cfg["time_in_force"] = str(data.get("time_in_force") or "gtc")
                body["stop_limit_order_config"] = cfg
            else:
                stop = data.get("stop_price") or data.get("stopPrice")
                if stop is None:
                    return None, "stop_loss needs stop_price."
                cfg["stop_price"] = str(stop)
                cfg["time_in_force"] = str(data.get("time_in_force") or "gtc")
                body["stop_loss_order_config"] = cfg
            if quote is not None:
                notional = float(quote)
            elif qty is not None and limit_price is not None:
                notional = float(qty) * float(limit_price)
    except (TypeError, ValueError):
        return None, "Quantity or price was not a number."
    if notional is not None and notional > RH.max_notional():
        return None, f"Notional ${notional:.2f} exceeds RH_MAX_NOTIONAL=${RH.max_notional():.2f}."
    if notional is not None and notional <= 0:
        return None, "Notional must be positive."
    return body, ""


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Api-Key, X-Target-Base-Url")
        self.send_header("Cache-Control", "no-store")

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        if path == "/api/health":
            st = RH.public_status()
            self._json(
                200,
                {
                    "ok": True,
                    "service": "pdragon-desk",
                    "runtime": "python",
                    "version": APP_VERSION,
                    "asOf": _now_iso(),
                    "stocks": "yahoo",
                    "crypto": "binance-vision",
                    "robinhood": {
                        "liveEnabledEnv": st["liveEnabledEnv"],
                        "credentialsPresent": st["credentialsPresent"],
                        "unlocked": st["unlocked"],
                        "killed": st["killed"],
                        "readOnlyAvailable": st["readOnlyAvailable"],
                        "stocksSupported": False,
                    },
                    "research": research_health(),
                },
            )
            return
        if path == "/api/sec/filings":
            ticker = (qs.get("ticker") or qs.get("symbol") or [""])[0]
            code, payload = handle_sec_filings(ticker)
            payload["asOf"] = _now_iso()
            self._json(code, payload)
            return
        if path == "/api/sec/facts":
            ticker = (qs.get("ticker") or qs.get("symbol") or [""])[0]
            code, payload = handle_sec_facts(ticker)
            payload["asOf"] = _now_iso()
            self._json(code, payload)
            return
        if path == "/api/crypto-info":
            ticker = (qs.get("symbol") or qs.get("ticker") or [""])[0]
            code, payload = handle_crypto_info(ticker)
            payload["asOf"] = _now_iso()
            self._json(code, payload)
            return
        if path == "/api/movers":
            asset = (qs.get("asset") or ["both"])[0]
            tab = (qs.get("tab") or ["gainers"])[0]
            window = (qs.get("window") or ["1d"])[0]
            try:
                min_price = float((qs.get("minPrice") or ["0"])[0] or 0)
            except ValueError:
                min_price = 0.0
            try:
                min_volume = float((qs.get("minVolume") or ["0"])[0] or 0)
            except ValueError:
                min_volume = 0.0
            try:
                count = int((qs.get("count") or ["25"])[0] or 25)
            except ValueError:
                count = 25
            raw_u = (qs.get("universe") or [""])[0]
            universe = [s.strip().upper() for s in raw_u.split(",") if s.strip()]
            code, payload = handle_movers(asset, tab, window, min_price, min_volume, count, universe, quote_fn=fetch_stock)
            payload["asOf"] = _now_iso()
            self._json(code, payload)
            return
        if path.startswith("/api/rh/"):
            self._handle_rh_get(path, qs)
            return
        if path == "/api/stocks":
            self._handle_stocks(qs)
            return
        if path in ("/api/crypto", "/api/crypto/klines"):
            self._handle_crypto(qs)
            return
        if path == "/api/crypto/tickers":
            self._handle_crypto_tickers()
            return
        if path == "/api/candles":
            self._handle_candles(qs)
            return
        if path in ("/", "/index.html"):
            self.path = "/index.html"
        return super().do_GET()

    def _handle_stocks(self, qs: dict) -> None:
        raw = (qs.get("symbols") or [""])[0]
        symbols = [s.strip().upper() for s in raw.replace(";", ",").split(",") if s.strip()]
        symbols = symbols[:40]
        if not symbols:
            self._json(400, {"ok": False, "error": "Pass ?symbols=SPY,AAPL,MSFT", "series": []})
            return
        series: list[dict[str, Any]] = []
        errors = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(fetch_stock, s): s for s in symbols}
            by_sym: dict[str, dict[str, Any]] = {}
            for fut in as_completed(futs):
                by_sym[futs[fut]] = fut.result()
        for s in symbols:
            row = by_sym.get(s) or {"symbol": s, "error": "Missing result", "candles": []}
            if row.get("error") or not row.get("candles"):
                errors += 1
            series.append(row)
        self._json(
            200,
            {
                "ok": errors < len(symbols),
                "source": "Yahoo Finance, Nasdaq fallback (via local helper)",
                "asOf": _now_iso(),
                "requested": len(symbols),
                "failed": errors,
                "series": series,
            },
        )

    def _handle_crypto_tickers(self) -> None:
        try:
            data = fetch_binance_tickers()
            self._json(
                200,
                {
                    "ok": True,
                    "source": "Binance Vision (via local helper)",
                    "asOf": _now_iso(),
                    "tickers": data,
                },
            )
        except Exception as e:
            self._json(502, {"ok": False, "error": str(e), "source": "Binance Vision", "tickers": []})

    def _handle_crypto(self, qs: dict) -> None:
        raw = (qs.get("symbols") or [""])[0]
        symbols = [s.strip().upper() for s in raw.replace(";", ",").split(",") if s.strip()]
        symbols = symbols[:40]
        if not symbols:
            self._json(400, {"ok": False, "error": "Pass ?symbols=BTCUSDT,ETHUSDT", "series": []})
            return
        series: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(fetch_binance_klines, s): s for s in symbols}
            by_sym: dict[str, dict[str, Any]] = {}
            for fut in as_completed(futs):
                by_sym[futs[fut]] = fut.result()
        failed = 0
        for s in symbols:
            row = by_sym.get(s) or {"symbol": s, "error": "Missing result", "candles": []}
            if row.get("error") or not row.get("candles"):
                failed += 1
            series.append(row)
        self._json(
            200,
            {
                "ok": failed < len(symbols),
                "source": "Binance Vision (via local helper)",
                "asOf": _now_iso(),
                "failed": failed,
                "series": series,
            },
        )

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/ai":
            self._handle_ai()
            return
        if path == "/api/ticket":
            self._handle_ticket()
            return
        if path.startswith("/api/rh/"):
            self._handle_rh_post(path)
            return
        self._json(404, {"ok": False, "error": "Not found"})

    def _handle_candles(self, qs: dict) -> None:
        symbol = ((qs.get("symbol") or qs.get("symbols") or [""])[0] or "").strip()
        interval = ((qs.get("interval") or ["1d"])[0] or "1d").strip()
        asset = ((qs.get("assetClass") or qs.get("asset") or [""])[0] or "").strip()
        if not symbol:
            self._json(400, {"ok": False, "error": "Pass ?symbol=AAPL&interval=1d&assetClass=equity", "candles": []})
            return
        # allow one symbol only
        symbol = symbol.split(",")[0].strip()
        row = fetch_candles(symbol, interval, asset)
        ok = bool(row.get("candles")) and not row.get("error")
        self._json(
            200 if ok else 502,
            {
                "ok": ok,
                "asOf": _now_iso(),
                "source": row.get("source"),
                "series": [row],
                "symbol": row.get("symbol") or symbol,
                "interval": interval,
                "assetClass": row.get("assetClass") or asset,
                "candles": row.get("candles") or [],
                "last": row.get("last"),
                "error": None if ok else (row.get("error") or "No candles"),
            },
        )

    def _handle_ai(self) -> None:
        try:
            body = self._read_json_body()
        except Exception as e:
            self._json(400, {"ok": False, "error": f"Invalid JSON: {e}"})
            return
        base = (
            (body.get("baseUrl") or body.get("base_url") or self.headers.get("X-Target-Base-Url") or os.environ.get("XAI_BASE_URL") or os.environ.get("AI_BASE_URL") or "")
        ).strip().rstrip("/")
        if not base:
            base = "https://api.x.ai/v1"
        if not base.startswith("http://") and not base.startswith("https://"):
            self._json(400, {"ok": False, "error": "baseUrl must be http(s)"})
            return
        key = body.get("apiKey") or body.get("api_key") or ""
        auth = self.headers.get("Authorization") or ""
        if not key and auth.lower().startswith("bearer "):
            key = auth[7:].strip()
        if not key:
            key = (os.environ.get("XAI_API_KEY") or os.environ.get("AI_API_KEY") or "").strip()
        want_models = str(body.get("path") or "").rstrip("/").endswith("models") or body.get("action") == "models"
        want_stream = bool(body.get("stream"))
        model = body.get("model")
        messages = body.get("messages")
        if not messages and isinstance(body.get("input"), list):
            messages = body.get("input")
        if not want_models and (not model or not messages):
            self._json(400, {"ok": False, "error": "Provide model and messages"})
            return

        headers = {
            "User-Agent": UA,
            "Accept": "text/event-stream, application/json" if want_stream else "application/json",
            "Accept-Encoding": "identity",
            "Content-Type": "application/json",
        }
        if key:
            headers["Authorization"] = "Bearer " + key

        bases = ai_candidate_bases(base)
        payload = None if want_models else {
            "model": model,
            "messages": messages,
            "temperature": body.get("temperature", 0.7),
            "max_tokens": body.get("max_tokens") or body.get("maxTokens") or 400,
            "stream": bool(want_stream),
        }
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        method = "GET" if want_models else "POST"
        last_err = None
        conn = resp = None
        chosen = None
        for b in bases:
            url = ai_join_url(b, "/models" if want_models else "/chat/completions")
            try:
                conn, resp = ai_open_upstream(method, url, data, headers, 120 if want_stream else 60)
            except Exception as e:
                last_err = e
                conn = resp = None
                continue
            if resp.status == 404 and b != bases[-1]:
                try:
                    resp.read()
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
                conn = resp = None
                continue
            chosen = url
            break
        if resp is None:
            self._json(502, {"ok": False, "error": redact(str(last_err or "Could not reach the AI server"))})
            return

        ctype = (resp.getheader("Content-Type") or "").lower()
        # Stream SSE (or anything that is not clearly JSON) through, chunk by chunk.
        looks_sse = "event-stream" in ctype or "text/plain" in ctype
        if want_stream and resp.status < 400 and (looks_sse or "json" not in ctype):
            try:
                self.send_response(resp.status)
                self._cors()
                self.send_header("Content-Type", resp.getheader("Content-Type") or "text/event-stream")
                self.send_header("Cache-Control", "no-store, no-transform")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                if chosen:
                    self.send_header("X-Pdragon-Upstream", chosen)
                self.end_headers()
                while True:
                    chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        break
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
            return

        try:
            raw = resp.read() or b""
            status = resp.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

        # Non-200: forward the upstream body verbatim so Jan errors stay readable.
        if status >= 400:
            try:
                self.send_response(status)
                self._cors()
                self.send_header("Content-Type", resp.getheader("Content-Type") or "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                if chosen:
                    self.send_header("X-Pdragon-Upstream", chosen)
                self.end_headers()
                self.wfile.write(raw)
                self.wfile.flush()
            except Exception:
                self._json(status, {"ok": False, "error": redact(raw.decode("utf-8", "replace")[:400] or f"Upstream HTTP {status}")})
            return

        # If a streamed request actually came back as JSON (or SSE mis-labeled),
        # pass the body through when it is already SSE text.
        if want_stream and raw.lstrip().startswith(b"data:"):
            try:
                self.send_response(status)
                self._cors()
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store, no-transform")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                self.wfile.flush()
            except Exception:
                pass
            return

        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            self._json(502, {"ok": False, "error": "Upstream returned non-JSON"})
            return
        if isinstance(parsed, dict):
            parsed.setdefault("ok", True)
        self._json(status if isinstance(status, int) else 200, parsed)

    def _handle_ticket(self) -> None:
        try:
            body = self._read_json_body()
        except Exception as e:
            self._json(400, {"ok": False, "error": f"Invalid JSON: {e}"})
            return
        ticket = strip_secrets(body)
        ticket.setdefault("mode", "paper")
        if ticket.get("mode") not in {"paper", "live"}:
            ticket["mode"] = "paper"
        # This endpoint only archives a ticket for later review. No brokerage calls.
        TICKETS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _now_iso().replace(":", "-").replace("+", "p")
        sym = re.sub(r"[^A-Za-z0-9._-]", "", str(ticket.get("symbol") or "TICKET"))[:16] or "TICKET"
        fname = f"ticket_{sym}_{ticket.get('mode')}_{stamp}.json"
        path = TICKETS_DIR / fname
        path.write_text(json.dumps(ticket, indent=2), encoding="utf-8")
        self._json(
            200,
            {
                "ok": True,
                "stored": True,
                "brokerage": False,
                "file": fname,
                "path": str(path),
                "asOf": _now_iso(),
                "note": "Saved locally for review only. No order was placed.",
            },
        )

    def _handle_rh_get(self, path: str, qs: dict) -> None:
        if path == "/api/rh/status":
            st = RH.fill_orders_allowed(RH.public_status(), {})
            # status itself shouldn't require confirmOrder — show env/session gates only
            st["orderBlockReasons"] = [
                r for r in st["orderBlockReasons"]
                if "confirmation phrase" not in r.lower()
                and "live switch" not in r.lower()
                and "per-order" not in r.lower()
            ]
            st["ordersAllowed"] = False  # never advertise live-ready from GET status alone
            st["sessionLive"] = RH.unlocked and RH.live_env() and RH.has_creds() and not RH.killed
            self._json(200, st)
            return
        # read-only routes need credentials, not live enable
        if not RH.has_creds():
            self._json(409, {"ok": False, "error": "Robinhood credentials are not configured on the helper.", "readOnly": True})
            return
        if not rh_signer_available():
            self._json(501, {"ok": False, "error": "Ed25519 signing is unavailable. pip install cryptography"})
            return
        if RH.killed:
            self._json(423, {"ok": False, "error": "Kill switch is on."})
            return
        mapping = {
            "/api/rh/test": "/api/v1/crypto/trading/accounts/",
            "/api/rh/account": "/api/v1/crypto/trading/accounts/",
            "/api/rh/holdings": "/api/v1/crypto/trading/holdings/",
            "/api/rh/pairs": "/api/v1/crypto/trading/trading_pairs/",
        }
        if path in mapping:
            code, data = rh_forward("GET", mapping[path])
            self._json(code if isinstance(code, int) else 502, {"ok": 200 <= int(code) < 300, "upstreamStatus": code, "data": data, "readOnly": True})
            return
        if path == "/api/rh/quotes":
            raw = (qs.get("symbols") or qs.get("symbol") or [""])[0]
            symbols = [s.strip().upper() for s in raw.replace(";", ",").split(",") if s.strip()][:8]
            if not symbols:
                self._json(400, {"ok": False, "error": "Pass ?symbols=BTC-USD,ETH-USD"})
                return
            qpath = "/api/v1/crypto/marketdata/best_bid_ask/?symbol=" + ",".join(symbols)
            code, data = rh_forward("GET", qpath)
            self._json(code if isinstance(code, int) else 502, {"ok": 200 <= int(code) < 300, "upstreamStatus": code, "data": data, "readOnly": True})
            return
        self._json(404, {"ok": False, "error": "Not found"})

    def _handle_rh_post(self, path: str) -> None:
        try:
            data = self._read_json_body()
        except Exception as e:
            self._json(400, {"ok": False, "error": "Invalid JSON"})
            return
        if path == "/api/rh/unlock":
            import hmac

            code = str(data.get("code") or data.get("unlockCode") or "").strip()
            if hmac.compare_digest(code, RH.unlock_code):
                RH.unlocked = True
                RH.killed = False
                self._json(200, {"ok": True, "unlocked": True, "note": "Session unlocked. Live orders still need RH_LIVE_ENABLED=1, ENABLE LIVE, the UI switch, limits, and a per-order confirm."})
            else:
                RH.unlocked = False
                self._json(401, {"ok": False, "unlocked": False, "error": "Unlock code did not match."})
            return
        if path == "/api/rh/kill":
            RH.killed = True
            RH.unlocked = False
            self._json(200, {"ok": True, "killed": True, "note": "Live is disabled for this process. Open orders were not cancelled."})
            return
        if path == "/api/rh/dry-run":
            if not RH.has_creds():
                self._json(409, {"ok": False, "error": "Credentials are not configured."})
                return
            order, err = _rh_safe_order_body(data.get("order") or data)
            if err:
                self._json(400, {"ok": False, "error": err, "dryRun": True})
                return
            body = json.dumps(order, separators=(",", ":"))
            upath = "/api/v1/crypto/trading/orders/"
            headers = rh_build_headers("POST", upath, body)
            # never return the private key; signature is ok to show for debugging
            self._json(
                200,
                {
                    "ok": True,
                    "dryRun": True,
                    "sent": False,
                    "method": "POST",
                    "path": upath,
                    "url": RH.base_url() + upath,
                    "body": order,
                    "headers": {
                        "x-api-key": "(present, redacted)",
                        "x-timestamp": headers["x-timestamp"],
                        "x-signature": headers["x-signature"],
                    },
                    "note": "Signed locally and not sent to Robinhood.",
                },
            )
            return
        if path == "/api/rh/orders":
            reasons = RH.order_block_reasons(data)
            if reasons:
                self._json(403, {"ok": False, "error": "Live order blocked.", "reasons": reasons, "sent": False})
                return
            order, err = _rh_safe_order_body(data.get("order") or data)
            if err:
                self._json(400, {"ok": False, "error": err, "sent": False})
                return
            body = json.dumps(order, separators=(",", ":"))
            code, upstream = rh_forward("POST", "/api/v1/crypto/trading/orders/", body)
            if 200 <= int(code) < 300:
                RH.bump_order_count()
            self._json(int(code) if isinstance(code, int) else 502, {"ok": 200 <= int(code) < 300, "upstreamStatus": code, "data": upstream, "sent": True, "mode": "live"})
            return
        if path.endswith("/cancel") or path.endswith("/cancel/"):
            reasons = RH.order_block_reasons(data)
            if reasons:
                self._json(403, {"ok": False, "error": "Cancel blocked.", "reasons": reasons, "sent": False})
                return
            oid = str(data.get("id") or data.get("order_id") or "").strip()
            m = re.search(r"/api/rh/orders/([^/]+)/cancel", path)
            if m:
                oid = m.group(1)
            if not oid:
                self._json(400, {"ok": False, "error": "Missing order id."})
                return
            if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", oid):
                self._json(400, {"ok": False, "error": "Invalid order id."})
                return
            upath = f"/api/v1/crypto/trading/orders/{oid}/cancel/"
            code, upstream = rh_forward("POST", upath, "")
            self._json(int(code) if isinstance(code, int) else 502, {"ok": 200 <= int(code) < 300, "upstreamStatus": code, "data": upstream, "sent": True})
            return
        self._json(404, {"ok": False, "error": "Not found"})


def main() -> int:
    parser = argparse.ArgumentParser(description="PDragonLabs Trading Desk local server")
    env_port = os.environ.get("PORT")
    default_port = DEFAULT_PORT
    if env_port and env_port.isdigit():
        default_port = int(env_port)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1 only)")
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        print("Warning: binding beyond localhost exposes this proxy. Prefer 127.0.0.1.", flush=True)
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"PDragonLabs Trading Desk  {url}", flush=True)
    print("APIs: /api/health  /api/stocks  /api/crypto  /api/candles  /api/ai  /api/ticket  /api/rh/*  /api/sec/*  /api/movers  /api/crypto-info", flush=True)
    print("SEC User-Agent:", __import__("research_server").sec_user_agent(), "— set SEC_USER_AGENT to your name + contact email.", flush=True)
    print("Binds to localhost. Keys are never logged or written to disk.", flush=True)
    print("Paper is the default. Official Robinhood Crypto API is OFF unless every live gate passes.", flush=True)
    print("Not financial advice. Ctrl+C to stop.", flush=True)
    print("Robinhood session unlock code (this process only, not stored): " + RH.unlock_code, flush=True)
    if not RH.live_env():
        print("RH_LIVE_ENABLED is off. Read-only crypto endpoints work if credentials are set; orders will be rejected.", flush=True)
    if not RH.has_creds():
        print("No RH_API_KEY / RH_PRIVATE_KEY_B64 loaded (env or robinhood.env).", flush=True)
    if not rh_signer_available():
        print("Ed25519 signer unavailable — pip install cryptography  (or PyNaCl).", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
