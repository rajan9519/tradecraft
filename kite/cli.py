"""JSON-first CLI for the Kite toolkit — the surface the Claude orchestrator
agent drives via Bash.

Every command prints a single JSON object/array to stdout. Errors print
{"error": "..."} and exit non-zero, so the agent can branch on parse + exit code.

Auth: supply the access_token yourself via KITE_ACCESS_TOKEN or
$KITE_CONFIG_DIR/config.json — there is no login flow here.

Examples
--------
  python -m kite.cli ltp INFY TCS
  python -m kite.cli quote NSE:RELIANCE
  python -m kite.cli history INFY --interval day --days 400 --indicators
  python -m kite.cli indicators INFY --days 400   # indicators only (compact)
  python -m kite.cli resolve INFY
  python -m kite.cli holdings
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from . import indicators
from .client import KiteClient, KiteError


def _out(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _fail(msg: str, code: int = 1) -> None:
    print(json.dumps({"error": msg}), file=sys.stdout)
    sys.exit(code)


def _date_range(args) -> tuple[str, str]:
    if args.from_date and args.to_date:
        return args.from_date, args.to_date
    end = date.today()
    start = end - timedelta(days=args.days)
    return start.isoformat(), end.isoformat()


def cmd_ltp(args, client_factory) -> None:
    _out(client_factory().ltp(args.symbols, args.exchange))


def cmd_quote(args, client_factory) -> None:
    _out(client_factory().quote(args.symbols, args.exchange))


def cmd_ohlc(args, client_factory) -> None:
    _out(client_factory().ohlc(args.symbols, args.exchange))


def cmd_resolve(args, client_factory) -> None:
    _out(client_factory().resolve(args.symbol, args.exchange))


def cmd_history(args, client_factory) -> None:
    kite = client_factory()
    frm, to = _date_range(args)
    candles = kite.historical(
        args.symbol, frm, to, interval=args.interval,
        exchange=args.exchange, oi=args.oi,
    )
    result = {
        "symbol": args.symbol.upper(), "exchange": args.exchange,
        "interval": args.interval, "from": frm, "to": to,
        "count": len(candles),
    }
    if args.indicators:
        result["indicators"] = indicators.compute_all(candles)
    if not args.no_candles:
        result["candles"] = candles
    _out(result)


def cmd_indicators(args, client_factory) -> None:
    kite = client_factory()
    frm, to = _date_range(args)
    candles = kite.historical(
        args.symbol, frm, to, interval=args.interval, exchange=args.exchange,
    )
    _out({
        "symbol": args.symbol.upper(), "exchange": args.exchange,
        "interval": args.interval, "from": frm, "to": to,
        "indicators": indicators.compute_all(candles),
    })


def cmd_holdings(args, client_factory) -> None:
    _out(client_factory().holdings())


def cmd_positions(args, client_factory) -> None:
    _out(client_factory().positions())


def cmd_margins(args, client_factory) -> None:
    _out(client_factory().margins(args.segment))


def cmd_profile(args, client_factory) -> None:
    _out(client_factory().profile())


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kite.cli", description="Zerodha Kite data tools (JSON output)")
    p.add_argument("--exchange", default="NSE", help="default exchange (NSE, BSE, NFO, MCX...)")
    sub = p.add_subparsers(dest="command", required=True)

    for name, fn in (("ltp", cmd_ltp), ("quote", cmd_quote), ("ohlc", cmd_ohlc)):
        sp = sub.add_parser(name, help=f"{name.upper()} for one or more symbols")
        sp.add_argument("symbols", nargs="+", help="e.g. INFY TCS  or  NSE:INFY")
        sp.set_defaults(func=fn)

    rs = sub.add_parser("resolve", help="symbol -> instrument token / metadata")
    rs.add_argument("symbol")
    rs.set_defaults(func=cmd_resolve)

    def add_hist_args(sp):
        sp.add_argument("symbol")
        sp.add_argument("--interval", default="day",
                        help="minute,3minute,5minute,10minute,15minute,30minute,60minute,day")
        sp.add_argument("--days", type=int, default=400, help="lookback if --from/--to omitted")
        sp.add_argument("--from", dest="from_date", help="YYYY-MM-DD")
        sp.add_argument("--to", dest="to_date", help="YYYY-MM-DD")

    h = sub.add_parser("history", help="historical candles (+ optional indicators)")
    add_hist_args(h)
    h.add_argument("--oi", action="store_true", help="include open interest")
    h.add_argument("--indicators", action="store_true", help="append indicator summary")
    h.add_argument("--no-candles", action="store_true", help="omit raw candles (summary only)")
    h.set_defaults(func=cmd_history)

    ind = sub.add_parser("indicators", help="compact technical-indicator summary only")
    add_hist_args(ind)
    ind.set_defaults(func=cmd_indicators)

    sub.add_parser("holdings", help="equity holdings").set_defaults(func=cmd_holdings)
    sub.add_parser("positions", help="open positions").set_defaults(func=cmd_positions)
    mg = sub.add_parser("margins", help="account margins")
    mg.add_argument("--segment", choices=["equity", "commodity"])
    mg.set_defaults(func=cmd_margins)
    sub.add_parser("profile", help="user profile").set_defaults(func=cmd_profile)
    return p


def main(argv=None) -> None:
    args = build_parser().parse_args(argv)
    # Lazily build the client so --help and arg errors don't require credentials.
    def factory() -> KiteClient:
        return KiteClient()
    try:
        args.func(args, factory)
    except KiteError as e:
        _fail(str(e))
    except Exception as e:  # noqa: BLE001 - CLI boundary, keep JSON contract
        _fail(f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
