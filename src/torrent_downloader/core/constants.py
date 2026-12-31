"""Application-wide constants: OpenAPI tags, process start time for uptime
tracking, and the pick fallback policy."""

import re
import time
from enum import Enum

TAG_SYSTEM = "System"
TAG_SEARCH = "Search"
TAG_TRANSFERS = "Transfer Management"
TAG_DISCOVER = "Discover"

API_START_TIME: float = time.time()

MAGNET_HASH_PATTERN = re.compile(r"xt=urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})")

PICK_EXCLUDE_MAX = 50
"""The most failed copies one pick can leave out."""


class PickFallback(str, Enum):
    LOWER = "lower"
    """Take the next lower resolution when the requested one has no candidate."""
    NONE = "none"
    """Only the requested resolution; otherwise nothing is picked."""
