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

_COUNTRY_SUFFIX = re.compile(r"\s\(?(?:us|uk|au|ca|nz)\)?$", re.I)
_ABSOLUTE_SUFFIX = re.compile(r"\s*-\s*\d+$")
"""What PTN leaves in the title of a four-digit absolute episode."""

_YEAR_AFTER_TITLE = re.compile(r"(?:us|uk|au|ca|nz)?((?:19|20)\d{2})")
_SEASONS_MARKER = re.compile(
    r"\bmini[\s._-]?series\b|\bbatch\b"
    r"|\b(?:the[\s._-]+)?complete[\s._-]+\w+[\s._-]+season\b"
    # "COMPLETE BLURAY" is a full disc, usually of a movie.
    r"|\bcomplete\b(?![\s._-]+(?:uhd|blu))",
    re.I,
)
"""Weaker than ``_COMPLETE_SERIES``: says "a show", never part of its title."""

_COMPLETE_SERIES = re.compile(
    r"\b(?:complete|full|entire)[\s._-]+(?:tv[\s._-]+)?(?:series|show|collection)\b", re.I
)


def _normalize(title: str) -> str:
    """Letters and digits only, without case or accents; "&" reads as "and"."""
    spelled = unicodedata.normalize("NFKD", title.replace("&", " and ")).casefold()
    return "".join(char for char in spelled if char.isalnum())


def _title_forms(name: str, parsed_title: str, media_type: MediaType) -> set[str]:
    if parse_absolute_episode(name) is not None:
        parsed_title = _ABSOLUTE_SUFFIX.sub("", parsed_title)
    forms = {_normalize(_COMPLETE_SERIES.sub("", parsed_title))}
    if media_type is MediaType.SHOW:
        forms |= {_normalize(_SEASONS_MARKER.split(parsed_title)[0])}
        # "The Office US" is how releases tell two shows of one name apart.
        forms |= {_normalize(_COUNTRY_SUFFIX.sub("", parsed_title.strip()))}
    return forms - {""}


def _names_country_title(name: str, titles: Iterable[str]) -> bool:
    """A picked "The Traitors (US)" against a release whose parse drops "(US)"."""
    spelled = _normalize(name)
    return any(
        _COUNTRY_SUFFIX.search(title) and spelled.startswith(_normalize(title)) for title in titles
    )


def _show_year(name: str, wanted: set[str]) -> int | None:
    """The year right after the title: when the show began. A later one is when
    that season aired, and the end of a range is when the show ended."""
    spelled = _normalize(name)
    for title in sorted(wanted, key=len, reverse=True):
        _, found, rest = spelled.partition(title)
        if found:
            match = _YEAR_AFTER_TITLE.match(rest)
            return int(match.group(1)) if match else None
    return None


def is_title_match(
    name: str, titles: Iterable[str], year: int | None, media_type: MediaType
) -> bool:
    """Whether ``name`` parses to one of ``titles``, the right kind and year.

    A name without a year passes the year check; for a show only the year next
    to the title counts. A show release must carry a
    season, an episode or a complete-series marker; a movie release must not
    carry a season or an episode.
    """
    parsed: dict[str, Any] = PTN.parse(strip_release_version(name))
    titles = list(titles)
    wanted = {_normalize(title) for title in titles} - {""}
    is_show = media_type is MediaType.SHOW
    named = bool(_title_forms(name, str(parsed.get("title") or ""), media_type) & wanted)
    if not named and not (is_show and _names_country_title(name, titles)):
        return False

    numbered = parsed.get("season") is not None or parsed.get("episode") is not None
    if not is_show:
        if numbered:
            return False
    elif not (
        numbered
        or parse_absolute_episode(name) is not None
        or _COMPLETE_SERIES.search(name)
        or _SEASONS_MARKER.search(name)
    ):
        return False

    release_year = _show_year(name, wanted) if is_show else parsed.get("year")
    if year is None or not isinstance(release_year, int):
        return True
    tolerance = 0 if is_show else MOVIE_YEAR_TOLERANCE
    return abs(release_year - year) <= tolerance
