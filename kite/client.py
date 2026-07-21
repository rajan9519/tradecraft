"""KiteConnect wrapper: auth/session persistence, symbol resolution, rate
limiting and history chunking. All methods return plain Python data structures
that serialise cleanly to JSON.

You supply the access_token yourself (no login / api_secret flow here).
Credentials are read from (in order of precedence):
  1. Environment: KITE_API_KEY, KITE_ACCESS_TOKEN
  2. .env file (project root or CWD) — loaded automatically via python-dotenv,
     so there is no need to `source` it manually. Shell-exported vars always
     win over .env, since .env is loaded without overriding existing env.
  3. Config file: $KITE_CONFIG_DIR/config.json  (default ~/.kite/config.json)
     e.g. {"api_key": "...", "access_token": "..."}

Only the access_token is strictly required; api_key is passed through if given.
Cached instrument dumps live under KITE_CONFIG_DIR so nothing is written into
the project tree.
"""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from kiteconnect import KiteConnect
from dotenv import load_dotenv



def _load_dotenv() -> None:
    """Load KITE_* vars from a .env file, if one exists, without overriding
    anything already exported in the shell. Checked in order: the project
    root (next to this package) and the current working directory."""
    project_root = Path(__file__).resolve().parent.parent
    for candidate in (project_root / ".env", Path.cwd() / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)


_load_dotenv()


# --- config / paths -------------------------------------------------------

def config_dir() -> Path:
    d = Path(os.environ.get("KITE_CONFIG_DIR", Path.home() / ".kite"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _config_file() -> Path:
    return config_dir() / "config.json"


def _load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    f = _config_file()
    if f.exists():
        cfg.update(json.loads(f.read_text()))
    if os.environ.get("KITE_API_KEY"):
        cfg["api_key"] = os.environ["KITE_API_KEY"]
    if os.environ.get("KITE_ACCESS_TOKEN"):
        cfg["access_token"] = os.environ["KITE_ACCESS_TOKEN"]
    return cfg


# --- rate limiting --------------------------------------------------------
# Zerodha's documented per-endpoint limits (requests/second). We throttle
# conservatively so a burst of agent calls never trips a 429.
_RATE_LIMITS = {"quote": 1.0, "historical": 3.0, "default": 8.0}
_last_call: dict[str, float] = {}


def _throttle(bucket: str) -> None:
    rate = _RATE_LIMITS.get(bucket, _RATE_LIMITS["default"])
    min_gap = 1.0 / rate
    now = time.monotonic()
    prev = _last_call.get(bucket, 0.0)
    wait = min_gap - (now - prev)
    if wait > 0:
        time.sleep(wait)
    _last_call[bucket] = time.monotonic()


# --- history chunking limits (max days per request per interval) ----------
_MAX_DAYS = {
    "minute": 60, "3minute": 100, "5minute": 100, "10minute": 100,
    "15minute": 200, "30minute": 200, "60minute": 400, "day": 2000,
}


class KiteError(RuntimeError):
    """Any error we want to surface as a clean JSON message to the agent."""


class KiteClient:
    def __init__(self) -> None:
        cfg = _load_config()
        self.api_key = cfg.get("api_key")
        access_token = cfg.get("access_token")
        if not access_token:
            raise KiteError(
                "No access_token. Set KITE_ACCESS_TOKEN or add it to "
                f"{_config_file()} , e.g. {{'api_key':..., 'access_token':...}}."
            )
        # api_key is passed through (Kite's servers use it in the auth header);
        # only the access_token is required from the caller's point of view.
        self.kite = KiteConnect(api_key=self.api_key or "", root="https://kite.zerodha.com")
        self.kite.set_access_token(access_token)
        self._has_session = True

    def _require_session(self) -> None:
        # A token is always present if construction succeeded. Kite will still
        # reject an expired/invalid token at call time with its own error, which
        # the CLI surfaces as JSON for the user to refresh.
        if not getattr(self, "_has_session", False):
            raise KiteError("No access_token configured.")

    # --- instruments / symbol resolution ---------------------------------
    def _instruments_cache(self, exchange: str) -> Path:
        return config_dir() / f"instruments_{exchange}.json"

    def instruments(self, exchange: str = "NSE", refresh: bool = False) -> list[dict]:
        """Instrument dump for an exchange, cached daily on disk."""
        cache = self._instruments_cache(exchange)
        if not refresh and cache.exists():
            payload = json.loads(cache.read_text())
            if payload.get("date") == date.today().isoformat():
                return payload["instruments"]
        self._require_session()
        _throttle("default")
        rows = self.kite.instruments(exchange)
        # date/expiry objects -> ISO strings for JSON safety
        clean = []
        for r in rows:
            rr = dict(r)
            exp = rr.get("expiry")
            if isinstance(exp, (date, datetime)):
                rr["expiry"] = exp.isoformat()
            clean.append(rr)
        cache.write_text(json.dumps({"date": date.today().isoformat(), "instruments": clean}))
        return clean

    def resolve(self, symbol: str, exchange: str = "NSE") -> dict[str, Any]:
        """'NSE:INFY' or 'INFY' -> instrument row (token, lot_size, etc.)."""
        if ":" in symbol:
            exchange, symbol = symbol.split(":", 1)
        symbol = symbol.upper()
        for r in self.instruments(exchange):
            if r.get("tradingsymbol") == symbol:
                return r
        raise KiteError(f"Symbol '{symbol}' not found on {exchange}.")

    def instrument_token(self, symbol: str, exchange: str = "NSE") -> int:
        return int(self.resolve(symbol, exchange)["instrument_token"])

    # --- live quotes ------------------------------------------------------
    @staticmethod
    def _keys(symbols: list[str], exchange: str) -> list[str]:
        return [s if ":" in s else f"{exchange}:{s.upper()}" for s in symbols]

    def quote(self, symbols: list[str], exchange: str = "NSE") -> dict[str, Any]:
        self._require_session()
        _throttle("quote")
        return self.kite.quote(self._keys(symbols, exchange))

    def ltp(self, symbols: list[str], exchange: str = "NSE") -> dict[str, Any]:
        self._require_session()
        _throttle("quote")
        return self.kite.ltp(self._keys(symbols, exchange))

    def ohlc(self, symbols: list[str], exchange: str = "NSE") -> dict[str, Any]:
        self._require_session()
        _throttle("quote")
        return self.kite.ohlc(self._keys(symbols, exchange))

    # --- historical -------------------------------------------------------
    def historical(
        self,
        symbol: str,
        from_date: str,
        to_date: str,
        interval: str = "day",
        exchange: str = "NSE",
        oi: bool = False,
        continuous: bool = False,
    ) -> list[dict[str, Any]]:
        """Candles between two dates (YYYY-MM-DD). Auto-chunks long ranges to
        respect Zerodha's per-request day limits and throttles to 3 req/s."""
        self._require_session()
        token = self.instrument_token(symbol, exchange)
        start = _parse_date(from_date)
        end = _parse_date(to_date)
        max_days = _MAX_DAYS.get(interval, 2000)

        candles: list[dict[str, Any]] = []
        cur = start
        step = timedelta(days=max_days)
        while cur <= end:
            chunk_end = min(cur + step - timedelta(days=1), end)
            _throttle("historical")
            rows = self.kite.historical_data(
                token,
                cur.strftime("%Y-%m-%d"),
                chunk_end.strftime("%Y-%m-%d"),
                interval,
                continuous=continuous,
                oi=oi,
            )
            for row in rows:
                rr = dict(row)
                if isinstance(rr.get("date"), (date, datetime)):
                    rr["date"] = rr["date"].isoformat()
                candles.append(rr)
            cur = chunk_end + timedelta(days=1)
        return candles

    # --- account ----------------------------------------------------------
    def holdings(self) -> Any:
        self._require_session()
        _throttle("default")
        return self.kite.holdings()

    def positions(self) -> Any:
        self._require_session()
        _throttle("default")
        return self.kite.positions()

    def margins(self, segment: str | None = None) -> Any:
        self._require_session()
        _throttle("default")
        return self.kite.margins(segment) if segment else self.kite.margins()

    def profile(self) -> Any:
        self._require_session()
        _throttle("default")
        return self.kite.profile()


def _parse_date(s: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise KiteError(f"Bad date '{s}'. Use YYYY-MM-DD or 'YYYY-MM-DD HH:MM:SS'.")
