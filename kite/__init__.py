"""Kite Connect toolkit for the Indian equity research agent.

Thin, JSON-first wrapper around Zerodha's pykiteconnect client, exposed as a
CLI (see ``kite/cli.py``) so the Claude orchestrator agent can fetch live and
historical market data via Bash.
"""

__all__ = ["client", "indicators", "cli"]
