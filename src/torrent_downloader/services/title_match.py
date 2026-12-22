"""Whether a release name is for the title the user picked. Pure."""

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

import PTN
from medialab_contracts import MediaType

from torrent_downloader.services.numbering import parse_absolute_episode, strip_release_version

MOVIE_YEAR_TOLERANCE = 1
"""Festival and general releases can fall in neighbouring years."""

_COUNTRY_SUFFIX = re.compile(r"\s(?:us|uk|au|ca|nz)$", re.I)
_COMPLETE_SERIES = re.compile(
    r"\b(?:complete|full|entire)[\s._-]+(?:tv[\s._-]+)?(?:series|show|collection)\b", re.I
)


def _normalize(title: str) -> str:
    """Letters and digits only, without case or accents; "&" reads as "and"."""
    spelled = unicodedata.normalize("NFKD", title.replace("&", " and ")).casefold()
    return "".join(char for char in spelled if char.isalnum())


def _title_forms(parsed_title: str, media_type: MediaType) -> set[str]:
    forms = {_normalize(_COMPLETE_SERIES.sub("", parsed_title))}
    if media_type is MediaType.SHOW:
        # "The Office US" is how releases tell two shows of one name apart.
        forms |= {_normalize(_COUNTRY_SUFFIX.sub("", parsed_title.strip()))}
    return forms - {""}


def is_title_match(
    name: str, titles: Iterable[str], year: int | None, media_type: MediaType
) -> bool:
    """Whether ``name`` parses to one of ``titles``, the right kind and year.

    A name without a year passes the year check. A show release must carry a
    season, an episode or a complete-series marker; a movie release must not
    carry a season or an episode.
    """
    parsed: dict[str, Any] = PTN.parse(strip_release_version(name))
    wanted = {_normalize(title) for title in titles}
    if not _title_forms(str(parsed.get("title") or ""), media_type) & wanted:
        return False

    numbered = parsed.get("season") is not None or parsed.get("episode") is not None
    if media_type is MediaType.MOVIE:
        if numbered:
            return False
    elif not (
        numbered or parse_absolute_episode(name) is not None or _COMPLETE_SERIES.search(name)
    ):
        return False

    release_year = parsed.get("year")
    if year is None or not isinstance(release_year, int):
        return True
    tolerance = MOVIE_YEAR_TOLERANCE if media_type is MediaType.MOVIE else 0
    return abs(release_year - year) <= tolerance
