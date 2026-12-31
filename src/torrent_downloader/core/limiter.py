"""Rate limiter instance shared across the application."""

from slowapi import Limiter
from slowapi.util import get_remote_address

RATE_LIMIT_DEFAULT = "60/minute"
RATE_LIMIT_SEARCH = "20/minute"
# Asked while someone types, a few times for one name.
RATE_LIMIT_SUGGEST = "240/minute"
# The gateway asks for every followed show after it starts.
RATE_LIMIT_ORIGIN = "120/minute"

limiter = Limiter(key_func=get_remote_address)
