"""Whether a release name is for the title the user picked. Pure."""

import re
import unicodedata
from collections.abc import Collection, Iterable
from typing import Any

from medialab_contracts import MediaType

from torrent_downloader.services.numbering import parse_absolute_episode, strip_release_version
from torrent_downloader.services.release_name import parse_release_name

MOVIE_YEAR_TOLERANCE = 1
"""Festival and general releases can fall in neighbouring years."""

_ABSOLUTE_SUFFIX = re.compile(r"\s*-\s*\d+$")
"""What PTN leaves in the title of a four-digit absolute episode."""

_COMPLETE_SERIES = re.compile(
    r"\b(?:complete|full|entire)[\s._-]+(?:tv[\s._-]+)?(?:series|show|collection)\b", re.I
)
_COUNTRY_CODES = {
    "usa": "US",
    "us": "US",
    "uk": "GB",
    "gb": "GB",
    "australia": "AU",
    "au": "AU",
    "canada": "CA",
    "ca": "CA",
    "nz": "NZ",
}
"""How release names and titles spell a country, against TMDB's code for it."""
_COUNTRY = "|".join(_COUNTRY_CODES)
_COUNTRY_SUFFIX = re.compile(rf"\s\(?(?:{_COUNTRY})\)?$", re.I)
_ALSO_KNOWN_AS = re.compile(r"\saka\s", re.I)
_COUNTRY_IN_TITLE = re.compile(rf"^(.+?)\s+(?:\(({_COUNTRY})\)|({_COUNTRY}))$", re.I)
_RELEASE_AFTER_TITLE = r"s\d|season\d|series\d|\d{1,2}x\d|(?:19|20)\d{2}|complete"
_SHORT_COUNTRY = {"US": "US", "GB": "UK", "AU": "AU", "CA": "CA", "NZ": "NZ"}
_YEAR_AFTER_TITLE = re.compile(
    rf"(?:{_COUNTRY})?"
    r"(?:(?:the)?(?:complete|full|entire)(?:tv)?(?:series|show|collection))?"
    r"((?:19|20)\d{2})(?!p)"
)
_RELEASE_TAG = (
    r"[\s._)\]-]*(?:$|[\[(]|(?:19|20)\d{2}\b|\d{3,4}[pi]\b|4k\b|s\d|season\b"
    r"|web|hdtv|blu-?ray|b[dr]rip|dvd|x26|h[\s.]?26|hevc|multi|dual)"
)
_FULL_DISC = r"(?!.*\b(?:blu-?ray|uhd|bd(?:25|50|66|100)?|dvd[59r]|ntsc|pal)\b)"
_SEASONS_MARKER = re.compile(
    rf"\b(?:mini[\s._-]?series|batch|(?:the[\s._-]+)?complete[\s._-]+\w+[\s._-]+season)\b"
    rf"(?={_RELEASE_TAG})"
    # A bare "COMPLETE" is also how full discs of movies are tagged.
    rf"|\bcomplete\b(?={_RELEASE_TAG}){_FULL_DISC}",
    re.I,
)
"""Says "a show" without a season number. Only release tags may follow, so a
soundtrack or a film collection does not pass."""


def _normalize(title: str) -> str:
    """Letters and digits only, without case or accents; "&" reads as "and"."""
    spelled = unicodedata.normalize("NFKD", title.replace("&", " and ")).casefold()
    return "".join(char for char in spelled if char.isalnum())


def is_same_title(one: str, other: str) -> bool:
    return _normalize(one) == _normalize(other)


def shared_title_key(title: str) -> str:
    """The same for "Love Island" and "Love Island USA"."""
    return _normalize(split_country(title)[0])


def _title_forms(name: str, parsed_title: str, media_type: MediaType) -> set[str]:
    if parse_absolute_episode(name) is not None:
        parsed_title = _ABSOLUTE_SUFFIX.sub("", parsed_title)
    forms = {_normalize(_COMPLETE_SERIES.sub("", parsed_title))}
    if media_type is MediaType.SHOW:
        forms |= {_normalize(_SEASONS_MARKER.split(parsed_title)[0])}
        # "The Office US" is how releases tell two shows of one name apart.
        forms |= {_normalize(_COUNTRY_SUFFIX.sub("", parsed_title.strip()))}
        forms |= {_normalize(part) for part in _ALSO_KNOWN_AS.split(parsed_title)}
    return forms - {""}


def says_complete_series(name: str) -> bool:
    return _COMPLETE_SERIES.search(name) is not None


def split_country(title: str) -> tuple[str, str | None]:
    """ "Love Island USA" is "Love Island" of ``US``. A title that merely ends in
    such a word ("This Is Us") splits too, which no caller minds."""
    match = _COUNTRY_IN_TITLE.match(title.strip())
    if match is None:
        return title, None
    return match[1], _COUNTRY_CODES[(match[2] or match[3]).casefold()]


def short_country_title(title: str) -> str | None:
    """How releases spell a title that ends in a country: "Love Island US".
    ``None`` when that is the title itself, or it names no country."""
    base, country = split_country(title)
    if country is None:
        return None
    short = f"{base} {_SHORT_COUNTRY[country]}"
    return None if _normalize(short) == _normalize(title) else short


def _country_after(name: str, title: str, own: Collection[str] = ()) -> str | None:
    """The country a release name carries straight after ``title``. TMDB's codes
    in ``own`` count too: "The Traitors IE"."""
    codes = _COUNTRY_CODES | {code.casefold(): code for code in own}
    wanted = _normalize(title)
    _, found, rest = _normalize(name).partition(wanted) if wanted else ("", "", "")
    spellings = "|".join(map(re.escape, codes))
    match = re.match(rf"({spellings})(?={_RELEASE_AFTER_TITLE})", rest) if found else None
    return codes[match[1]] if match else None


def _names_country_title(name: str, titles: Iterable[str]) -> bool:
    """A picked "The Traitors (US)" or "Love Island USA" against any spelling of
    that country, also where the parse drops it."""
    spelled = _normalize(name)
    for title in titles:
        base, country = split_country(title)
        if country is None or not spelled.startswith(_normalize(base)):
            continue
        if _country_after(name, base) == country:
            return True
    return False


def _said_countries(name: str, titles: Iterable[str], countries: Collection[str]) -> set[str]:
    """The countries the name carries after one of ``titles``."""
    said = (_country_after(name, title, countries) for title in titles)
    return {country for country in said if country is not None}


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
    name: str,
    titles: Iterable[str],
    year: int | None,
    media_type: MediaType,
    *,
    needs_year: bool = False,
    countries: Collection[str] = (),
) -> bool:
    """Whether ``name`` parses to one of ``titles``, the right kind and year.

    A name without a year passes the year check, but not for a movie with
    ``needs_year``: nobody looks at an automatic pick. For a show only the year next
    to the title counts. A show release must carry a
    season, an episode or a complete-series marker; a movie release must not
    carry a season or an episode. With ``countries``, the TMDB codes a show is
    from, "Love Island US" is not the British show.
    """
    parsed: dict[str, Any] = parse_release_name(strip_release_version(name))
    titles = list(titles)
    wanted = {_normalize(title) for title in titles} - {""}
    is_show = media_type is MediaType.SHOW
    named = bool(_title_forms(name, str(parsed.get("title") or ""), media_type) & wanted)
    said = _said_countries(name, titles, countries) if is_show and countries else set()
    if said and said.isdisjoint(countries):
        return False
    # "The Traitors IE" is named by its country, whatever the parse made of it.
    is_by_country = _normalize(name).startswith(tuple(wanted)) and bool(said)
    if not (named or is_by_country or (is_show and _names_country_title(name, titles))):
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
        return is_show or not needs_year
    tolerance = 0 if is_show else MOVIE_YEAR_TOLERANCE
    return abs(release_year - year) <= tolerance
