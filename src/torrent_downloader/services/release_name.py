"""What the name of a release says."""

from functools import lru_cache
from typing import Any

import PTN

_NAMES_KEPT = 8192


@lru_cache(maxsize=_NAMES_KEPT)
def parse_release_name(name: str) -> dict[str, Any]:
    """Parsing takes milliseconds, and one search looks at each name several times.
    The answer is shared: it is only read."""
    parsed: dict[str, Any] = PTN.parse(name)
    return parsed
