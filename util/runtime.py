"""Shared state for the standalone HTTP service."""
from types import SimpleNamespace

temp = SimpleNamespace(LAST_HEARTBEAT=0.0, BOT_HEALTHY=False, U_NAME=None)
