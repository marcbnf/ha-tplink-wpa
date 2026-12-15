"""Constants for the TP-Link Powerline integration."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Final

DOMAIN: Final = "tplink_plc"

CONF_PROFILE: Final = "profile"
CONF_EXPERIMENTAL: Final = "experimental"

DEFAULT_SCAN_INTERVAL: Final = timedelta(seconds=60)
MIN_SCAN_INTERVAL: Final = 60
MAX_SCAN_INTERVAL: Final = 3600

# "Pause" button: no poll for this long, so the web interface can be used.
PAUSE_DURATION: Final = timedelta(minutes=30)

PROFILES_DIR: Final = Path(__file__).parent / "profiles"
