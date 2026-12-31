"""TMDB API client functions: multi-search, details, discover lists, episodes, videos."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import chain, zip_longest
from typing import Any

import requests
from medialab_contracts import (
    CREDENTIAL_TMDB_API_KEY,
    DiscoverItem,
    DiscoverList,
    DiscoverResponse,
    Episode,
    EpisodeGroupInfo,
    EpisodeGroupsResponse,
    Genre,
    GenresResponse,
    MediaType,
    MovieAvailability,
    Season,
    SeriesEpisodesResponse,
    ShowNumbering,
    ShowOrigin,
    Video,
    VideosResponse,
    VideoType,
)

from torrent_downloader.core.cache import app_cache
from torrent_downloader.core.config import config
from torrent_downloader.core.credentials import credentials
from torrent_downloader.core.logger import app_logger
from torrent_downloader.services.discover_lists import QUERIES, ListQuery, lists_on
from torrent_downloader.services.numbering import (
    GroupSeason,
    build_numbering,
    identity_numbering,
    parse_group_seasons,
    select_auto,
)
from torrent_downloader.services.title_match import (
    is_same_title,
    shared_title_key,
    split_country,
)

TMDB_BASE_URL: str = "https://api.themoviedb.org/3"
TMDB_SEARCH_URL: str = f"{TMDB_BASE_URL}/search/multi"
TMDB_MOVIE_URL: str = f"{TMDB_BASE_URL}/movie"
TMDB_TV_URL: str = f"{TMDB_BASE_URL}/tv"
HTTP_STATUS_OK: int = 200
HTTP_STATUS_UNAUTHORIZED: int = 401
HTTP_STATUS_NOT_FOUND: int = 404
TMDB_CONFIGURATION_URL: str = f"{TMDB_BASE_URL}/configuration"
VALID_MEDIA_TYPES: set[str] = {"movie", "tv"}
TMDB_REQUEST_TIMEOUT_SECONDS: int = 10


class TmdbUnavailableError(Exception):
    """TMDB is unconfigured, unreachable, or answered with an error."""


class TmdbNotFoundError(TmdbUnavailableError):
    """TMDB has no such title or person. A subclass, so callers that only
    catch ``TmdbUnavailableError`` keep their behaviour."""


def _get_or_unavailable(url: str, params: dict[str, Any]) -> requests.Response:
    """One TMDB GET. A transport failure (DNS, timeout, refused) is a typed
    error, never silently an empty result."""
    try:
        response = requests.get(url, params=params, timeout=TMDB_REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as error:
        credentials.mark_unreachable(CREDENTIAL_TMDB_API_KEY, str(error))
        raise TmdbUnavailableError(f"TMDB request failed: {url}") from error
    if response.status_code == HTTP_STATUS_UNAUTHORIZED:
        credentials.mark_invalid(
            CREDENTIAL_TMDB_API_KEY, f"TMDB returned HTTP {response.status_code}"
        )
    elif response.status_code == HTTP_STATUS_OK:
        credentials.mark_ok(CREDENTIAL_TMDB_API_KEY)
    return response


def probe_tmdb() -> None:
    """One read-only call that exercises the key; the GET path records the outcome."""
    if not config.tmdb_api_key:
        credentials.mark_invalid(CREDENTIAL_TMDB_API_KEY, "TMDB API key is not configured")
        return
    try:
        _get_or_unavailable(TMDB_CONFIGURATION_URL, {"api_key": config.tmdb_api_key})
    except TmdbUnavailableError:
        return


@app_cache.memoize(expire=config.cache_expiration_seconds)
def search_tmdb_multi(query: str) -> list[dict[str, Any]]:
    """Queries TMDB for matching media and caches the response."""
    if not config.tmdb_api_key:
        return []

    params: dict[str, str] = {
        "api_key": config.tmdb_api_key,
        "query": query,
        "language": config.target_language,
    }

    response: requests.Response = _get_or_unavailable(TMDB_SEARCH_URL, params)

    if response.status_code == HTTP_STATUS_OK:
        data: dict[str, Any] = response.json()
        results: list[dict[str, Any]] = data.get("results", [])
        return [item for item in results if item.get("media_type") in VALID_MEDIA_TYPES]

    return []


def extract_year(tmdb_item: dict[str, Any]) -> str:
    """Extracts the initial release year from a TMDB payload."""
    date_str: str = tmdb_item.get("release_date", "") or tmdb_item.get("first_air_date", "")
    if date_str:
        return date_str.split("-")[0]
    return ""


def extract_title(tmdb_item: dict[str, Any]) -> str:
    """Extracts the primary title from a TMDB payload."""
    return tmdb_item.get("title", "") or tmdb_item.get("name", "")


def extract_media_type(tmdb_item: dict[str, Any]) -> str:
    """Extracts the media type from a TMDB payload."""
    return tmdb_item.get("media_type", "")


@app_cache.memoize(expire=config.cache_expiration_seconds)
def get_movie_details(movie_id: int) -> dict[str, Any]:
    """Fetches full movie details from TMDB by movie ID."""
    if not config.tmdb_api_key:
        return {}

    params: dict[str, str] = {
        "api_key": config.tmdb_api_key,
        "language": config.target_language,
    }

    response: requests.Response = _get_or_unavailable(f"{TMDB_MOVIE_URL}/{movie_id}", params)

    if response.status_code == HTTP_STATUS_OK:
        return response.json()

    return {}


@app_cache.memoize(expire=config.cache_expiration_seconds)
def get_tv_details(series_id: int) -> dict[str, Any]:
    """Fetches full TV series details from TMDB by series ID."""
    if not config.tmdb_api_key:
        return {}

    params: dict[str, str] = {
        "api_key": config.tmdb_api_key,
        "language": config.target_language,
    }

    response: requests.Response = _get_or_unavailable(f"{TMDB_TV_URL}/{series_id}", params)

    if response.status_code == HTTP_STATUS_OK:
        return response.json()

    return {}


# Discover: trending, popular-by-genre and genre lists. Cached with explicit
# get/set so ``discover_cache_seconds`` is read at write time, not at import.

DISCOVER_MIN_VOTES: int = 200
DISCOVER_SORT_BY: str = "popularity.desc"
TRENDING_WINDOW: str = "week"
# TMDB rejects page numbers above this, whatever total_pages reports.
TMDB_MAX_PAGE: int = 500
TMDB_FIRST_PAGE: int = 1
YEAR_LENGTH: int = 4

ENDPOINT_TRENDING: str = "trending"
ENDPOINT_DISCOVER: str = "discover"
ENDPOINT_GENRES: str = "genre"
ENDPOINT_RECOMMENDATIONS: str = "recommendations"
ENDPOINT_RELEASE_DATES: str = "release_dates"
CACHE_NAMESPACE_DISCOVER: str = "tmdb_discover"

TMDB_TYPE_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: "movie",
    MediaType.SHOW: "tv",
}
TITLE_FIELD_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: "title",
    MediaType.SHOW: "name",
}
DATE_FIELD_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: "release_date",
    MediaType.SHOW: "first_air_date",
}

# "Released" means out at home, where a retail-quality release can exist: a
# movie with a digital (4) or physical (5) release date by today, a show that
# has started airing. Theatrical-only movies have only cam releases. Shows have
# no theatrical window, so released shows stay on trending (popularity alone
# is dominated by decades-old procedurals) minus the ones not yet aired.
RELEASE_TYPE_DIGITAL: int = 4
RELEASE_TYPE_PHYSICAL: int = 5
HOME_RELEASE_TYPES: frozenset[int] = frozenset({RELEASE_TYPE_DIGITAL, RELEASE_TYPE_PHYSICAL})
RELEASE_TYPE_TV: int = 6
WATCHABLE_AT_HOME_TYPES: frozenset[int] = HOME_RELEASE_TYPES | {RELEASE_TYPE_TV}
RELEASE_TYPE_FILTER_SEPARATOR: str = "|"
RELEASE_TYPE_LIMITED: int = 2
RELEASE_TYPE_THEATRICAL: int = 3
CINEMA_RELEASE_TYPES: frozenset[int] = frozenset({RELEASE_TYPE_LIMITED, RELEASE_TYPE_THEATRICAL})
"""Not premieres (1), after which nothing is out yet."""
# Entries under the plain name do not say whether a movie was cancelled.
CACHE_KEY_AVAILABILITY: str = "availability-2"
STATUS_CANCELLED: str = "Canceled"
CACHE_KEY_LIST: str = "list"
ISO_DATE_LENGTH: int = 10
RELEASED_DATE_PARAM_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: "release_date.lte",
    MediaType.SHOW: "first_air_date.lte",
}


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _local_date() -> date:
    """The day at home (``TZ``): Halloween ends at midnight there, not in UTC."""
    return datetime.now().astimezone().date()


def _tmdb_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    if not config.tmdb_api_key:
        raise TmdbUnavailableError("TMDB API key is not configured.")
    query: dict[str, Any] = {
        "api_key": config.tmdb_api_key,
        "language": config.target_language,
        **params,
    }
    response: requests.Response = _get_or_unavailable(f"{TMDB_BASE_URL}/{path}", query)
    if response.status_code == HTTP_STATUS_NOT_FOUND:
        raise TmdbNotFoundError(f"TMDB has no {path}")
    if response.status_code != HTTP_STATUS_OK:
        raise TmdbUnavailableError(f"TMDB returned {response.status_code} for {path}")
    return response.json()


def _to_discover_item(raw: dict[str, Any], media_type: MediaType) -> DiscoverItem:
    date: str = raw.get(DATE_FIELD_BY_MEDIA_TYPE[media_type]) or ""
    return DiscoverItem(
        tmdb_id=raw["id"],
        media_type=media_type,
        title=raw.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type]) or "",
        year=date[:YEAR_LENGTH] or None,
        overview=raw.get("overview") or "",
        vote_average=raw.get("vote_average") or 0.0,
        poster_path=raw.get("poster_path"),
    )


def _to_discover_items(raws: Iterable[dict[str, Any]], media_type: MediaType) -> list[DiscoverItem]:
    listed = list(raws)
    items = [_to_discover_item(raw, media_type) for raw in listed]
    if media_type is MediaType.SHOW:
        countries = countries_of_shared_names(listed)
        for item in items:
            item.country = countries.get(item.tmdb_id)
    return items


def _out_at_home_params(media_type: MediaType, today: str) -> dict[str, Any]:
    params: dict[str, Any] = {RELEASED_DATE_PARAM_BY_MEDIA_TYPE[media_type]: today}
    if media_type is MediaType.MOVIE:
        params["with_release_type"] = RELEASE_TYPE_FILTER_SEPARATOR.join(
            str(kind) for kind in sorted(HOME_RELEASE_TYPES)
        )
    return params


def get_discover(
    media_type: MediaType,
    genre: int | None = None,
    page: int = TMDB_FIRST_PAGE,
    released: bool = False,
) -> DiscoverResponse:
    """One TMDB page: trending this week, or the most popular in ``genre``.
    ``released`` keeps only titles out at home: movies switch to the most
    popular with a home release (``HOME_RELEASE_TYPES``), shows stay on
    trending (or the genre list) minus those not yet aired."""
    released_movie: bool = released and media_type is MediaType.MOVIE
    use_discover: bool = genre is not None or released_movie
    endpoint: str = ENDPOINT_DISCOVER if use_discover else ENDPOINT_TRENDING
    today: str | None = _today() if released else None
    key = (
        CACHE_NAMESPACE_DISCOVER,
        endpoint,
        media_type.value,
        genre,
        page,
        config.target_language,
        today,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return DiscoverResponse.model_validate(cached)

    tmdb_type: str = TMDB_TYPE_BY_MEDIA_TYPE[media_type]
    params: dict[str, Any] = {"page": page}
    if not use_discover:
        path = f"{ENDPOINT_TRENDING}/{tmdb_type}/{TRENDING_WINDOW}"
    else:
        path = f"{ENDPOINT_DISCOVER}/{tmdb_type}"
        params |= {"sort_by": DISCOVER_SORT_BY, "vote_count.gte": DISCOVER_MIN_VOTES}
        if genre is not None:
            params["with_genres"] = genre
        if today is not None:
            params |= _out_at_home_params(media_type, today)
    data: dict[str, Any] = _tmdb_get(path, params)

    results: list[dict[str, Any]] = data.get("results", [])
    if today is not None and not use_discover:
        results = [raw for raw in results if _is_released(raw, media_type, today)]
    result = DiscoverResponse(
        items=_to_discover_items(results, media_type),
        page=data.get("page", page),
        total_pages=min(data.get("total_pages", page), TMDB_MAX_PAGE),
        cached_at=datetime.now(UTC),
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result


def get_discover_list(
    media_type: MediaType, listing: DiscoverList, page: int = TMDB_FIRST_PAGE
) -> DiscoverResponse:
    """One page of a list that is not a genre. A list made of several queries
    takes a title from each in turn, and names none twice on a page.
    Raises ``KeyError`` for a list this media type does not have."""
    if listing is DiscoverList.TRENDING:
        return get_discover(media_type, page=page)
    queries: tuple[ListQuery, ...] = QUERIES[media_type][listing]
    today: str = _today()
    key = (
        CACHE_NAMESPACE_DISCOVER,
        CACHE_KEY_LIST,
        media_type.value,
        listing.value,
        page,
        config.target_language,
        today,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return DiscoverResponse.model_validate(cached)

    path: str = f"{ENDPOINT_DISCOVER}/{TMDB_TYPE_BY_MEDIA_TYPE[media_type]}"
    pages: list[dict[str, Any]] = [
        _tmdb_get(
            path,
            {
                "page": page,
                **query.params,
                **(_out_at_home_params(media_type, today) if query.out_at_home else {}),
            },
        )
        for query in queries
    ]
    in_turn = chain.from_iterable(zip_longest(*(data.get("results", []) for data in pages)))
    by_id: dict[int, dict[str, Any]] = {}
    for raw in in_turn:
        if raw is not None:
            by_id.setdefault(raw["id"], raw)
    result = DiscoverResponse(
        items=_to_discover_items(by_id.values(), media_type),
        page=page,
        total_pages=min(max(data.get("total_pages", page) for data in pages), TMDB_MAX_PAGE),
        cached_at=datetime.now(UTC),
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result


def _dates_of(release_dates: dict[str, Any], types: frozenset[int]) -> list[str]:
    """ISO dates of these release types in any region."""
    return [
        entry["release_date"][:ISO_DATE_LENGTH]
        for region in release_dates.get("results", [])
        for entry in region.get("release_dates", [])
        if entry.get("type") in types and entry.get("release_date")
    ]


def get_movie_availability(movie_id: int) -> MovieAvailability:
    """The earliest cinema and home release of a movie in any region. TMDB's
    single release date stands in for the cinema when there is neither. Also
    whether the movie was cancelled."""
    key = (CACHE_NAMESPACE_DISCOVER, CACHE_KEY_AVAILABILITY, movie_id)
    cached = app_cache.get(key)
    if cached is not None:
        return MovieAvailability.model_validate(cached)
    data = _tmdb_get(f"movie/{movie_id}", {"append_to_response": ENDPOINT_RELEASE_DATES})
    releases: dict[str, Any] = data.get(ENDPOINT_RELEASE_DATES) or {}
    home = min(_dates_of(releases, WATCHABLE_AT_HOME_TYPES), default=None)
    cinema = min(_dates_of(releases, CINEMA_RELEASE_TYPES), default=None)
    if cinema is None and home is None:
        cinema = data.get(DATE_FIELD_BY_MEDIA_TYPE[MediaType.MOVIE]) or None
    result = MovieAvailability.model_validate(
        {
            "cinema_date": cinema,
            "home_date": home,
            "is_cancelled": data.get(FIELD_STATUS) == STATUS_CANCELLED,
        }
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result


def _movie_home_release_dates(movie_id: int) -> list[str]:
    """ISO dates of every digital or physical release of a movie, any region.
    Cached per movie, since each recommendation list re-checks the same titles."""
    key = (CACHE_NAMESPACE_DISCOVER, ENDPOINT_RELEASE_DATES, movie_id)
    cached = app_cache.get(key)
    if cached is not None:
        return list(cached)
    data: dict[str, Any] = _tmdb_get(f"movie/{movie_id}/{ENDPOINT_RELEASE_DATES}", {})
    dates = _dates_of(data, HOME_RELEASE_TYPES)
    app_cache.set(key, dates, expire=config.discover_cache_seconds)
    return dates


def _is_released(raw: dict[str, Any], media_type: MediaType, today: str) -> bool:
    if media_type is MediaType.SHOW:
        first_air_date: str = raw.get(DATE_FIELD_BY_MEDIA_TYPE[media_type]) or ""
        return bool(first_air_date) and first_air_date <= today
    return any(date <= today for date in _movie_home_release_dates(raw["id"]))


def get_recommendations(
    media_type: MediaType, tmdb_id: int, released: bool = False, limit: int | None = None
) -> DiscoverResponse:
    """TMDB's recommendations for a title, first page, in TMDB's order.
    ``released`` keeps only titles out at home; ``limit`` caps the list and
    stops the per-title release checks once it is full."""
    today: str | None = _today() if released else None
    key = (
        CACHE_NAMESPACE_DISCOVER,
        ENDPOINT_RECOMMENDATIONS,
        media_type.value,
        tmdb_id,
        limit,
        config.target_language,
        today,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return DiscoverResponse.model_validate(cached)

    tmdb_type: str = TMDB_TYPE_BY_MEDIA_TYPE[media_type]
    data: dict[str, Any] = _tmdb_get(
        f"{tmdb_type}/{tmdb_id}/{ENDPOINT_RECOMMENDATIONS}", {"page": TMDB_FIRST_PAGE}
    )
    kept: list[dict[str, Any]] = []
    for raw in data.get("results", []):
        if limit is not None and len(kept) >= limit:
            break
        if today is not None and not _is_released(raw, media_type, today):
            continue
        kept.append(raw)

    result = DiscoverResponse(
        items=_to_discover_items(kept, media_type),
        page=TMDB_FIRST_PAGE,
        total_pages=TMDB_FIRST_PAGE,
        cached_at=datetime.now(UTC),
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result


def get_genres(media_type: MediaType) -> GenresResponse:
    """TMDB's genre list for the media type, in ``target_language``, and the
    other lists on offer today."""
    genres = _tmdb_genres(media_type)
    return GenresResponse(genres=genres, lists=lists_on(_local_date(), media_type))


def _tmdb_genres(media_type: MediaType) -> list[Genre]:
    key = (CACHE_NAMESPACE_DISCOVER, ENDPOINT_GENRES, media_type.value, config.target_language)
    cached = app_cache.get(key)
    if cached is not None:
        return GenresResponse.model_validate(cached).genres

    tmdb_type: str = TMDB_TYPE_BY_MEDIA_TYPE[media_type]
    data: dict[str, Any] = _tmdb_get(f"{ENDPOINT_GENRES}/{tmdb_type}/list", {})
    result = GenresResponse.model_validate({"genres": data.get("genres", [])})
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result.genres


# Series episodes: every season and episode of a show, specials excluded.
# Cached like discover, since a season list changes only when TMDB adds an
# episode, days apart.

ENDPOINT_TV: str = "tv"
ENDPOINT_SEASON: str = "season"
ENDPOINT_EPISODES: str = "episodes"
PARAM_APPEND_TO_RESPONSE: str = "append_to_response"
APPEND_SEPARATOR: str = ","
# TMDB accepts at most this many appended sub-requests per call.
TMDB_APPEND_MAX_SEASONS: int = 20
SPECIALS_SEASON_NUMBER: int = 0

FIELD_SEASONS: str = "seasons"
FIELD_EPISODES: str = "episodes"
FIELD_STATUS: str = "status"
FIELD_NEXT_EPISODE: str = "next_episode_to_air"
FIELD_SEASON_NUMBER: str = "season_number"
FIELD_EPISODE_NUMBER: str = "episode_number"
FIELD_NAME: str = "name"
FIELD_AIR_DATE: str = "air_date"
FIELD_OVERVIEW: str = "overview"
FIELD_STILL_PATH: str = "still_path"
FIELD_RUNTIME: str = "runtime"
FIELD_EPISODE_COUNT: str = "episode_count"
FIELD_POSTER_PATH: str = "poster_path"


def _season_key(season_number: int) -> str:
    """The path suffix TMDB uses both in URLs and as the appended-response key."""
    return f"{ENDPOINT_SEASON}/{season_number}"


def _to_episode(raw: dict[str, Any]) -> Episode:
    return Episode(
        season=raw[FIELD_SEASON_NUMBER],
        episode=raw[FIELD_EPISODE_NUMBER],
        title=raw.get(FIELD_NAME) or "",
        air_date=raw.get(FIELD_AIR_DATE) or None,
        overview=raw.get(FIELD_OVERVIEW) or "",
        still_path=raw.get(FIELD_STILL_PATH),
        runtime_minutes=raw.get(FIELD_RUNTIME),
    )


def _to_season(raw: dict[str, Any]) -> Season:
    return Season(
        season=raw[FIELD_SEASON_NUMBER],
        name=raw.get(FIELD_NAME) or "",
        episode_count=raw.get(FIELD_EPISODE_COUNT) or 0,
        air_date=raw.get(FIELD_AIR_DATE) or None,
        poster_path=raw.get(FIELD_POSTER_PATH),
        overview=raw.get(FIELD_OVERVIEW) or "",
    )


def _fetch_series_with_seasons(
    series_id: int, season_numbers: list[int]
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Refetches the series with every season appended, one round trip."""
    series_path: str = f"{ENDPOINT_TV}/{series_id}"
    appended: str = APPEND_SEPARATOR.join(_season_key(n) for n in season_numbers)
    data: dict[str, Any] = _tmdb_get(series_path, {PARAM_APPEND_TO_RESPONSE: appended})
    return data, {n: data.get(_season_key(n)) or {} for n in season_numbers}


def _fetch_seasons_individually(
    series_id: int, season_numbers: list[int]
) -> dict[int, dict[str, Any]]:
    series_path: str = f"{ENDPOINT_TV}/{series_id}"
    return {n: _tmdb_get(f"{series_path}/{_season_key(n)}", {}) for n in season_numbers}


def get_series_episodes(series_id: int) -> SeriesEpisodesResponse:
    """Every season and episode of a show in (season, episode) order, specials dropped."""
    key = (CACHE_NAMESPACE_DISCOVER, ENDPOINT_EPISODES, series_id, config.target_language)
    cached = app_cache.get(key)
    if cached is not None:
        return SeriesEpisodesResponse.model_validate(cached)

    series: dict[str, Any] = _tmdb_get(f"{ENDPOINT_TV}/{series_id}", {})
    season_summaries: list[dict[str, Any]] = sorted(
        (
            raw
            for raw in series.get(FIELD_SEASONS, [])
            if raw.get(FIELD_SEASON_NUMBER) != SPECIALS_SEASON_NUMBER
        ),
        key=lambda raw: raw[FIELD_SEASON_NUMBER],
    )
    season_numbers: list[int] = [raw[FIELD_SEASON_NUMBER] for raw in season_summaries]

    season_details: dict[int, dict[str, Any]]
    if not season_numbers:
        season_details = {}
    elif len(season_numbers) <= TMDB_APPEND_MAX_SEASONS:
        series, season_details = _fetch_series_with_seasons(series_id, season_numbers)
    else:
        season_details = _fetch_seasons_individually(series_id, season_numbers)

    episodes: list[Episode] = [
        _to_episode(raw)
        for n in season_numbers
        for raw in sorted(
            season_details[n].get(FIELD_EPISODES, []), key=lambda raw: raw[FIELD_EPISODE_NUMBER]
        )
    ]
    next_raw: dict[str, Any] | None = series.get(FIELD_NEXT_EPISODE)
    result = SeriesEpisodesResponse(
        tmdb_id=series_id,
        seasons=[_to_season(raw) for raw in season_summaries],
        episodes=episodes,
        next_episode=_to_episode(next_raw) if next_raw else None,
        status=series.get(FIELD_STATUS) or "",
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result


ENDPOINT_ALTERNATIVE_TITLES: str = "alternative_titles"
FIELD_ORIGIN_COUNTRY: str = "origin_country"
FIELD_PRODUCTION_COUNTRIES: str = "production_countries"
FIELD_COUNTRY_CODE: str = "iso_3166_1"
FIELD_ORIGINAL_NAME: str = "original_name"
FIELD_ALTERNATIVE_TITLE: str = "title"
FIELD_ORIGINAL_LANGUAGE: str = "original_language"
ENDPOINT_SEARCH_TV: str = "search/tv"
ENDPOINT_COUNTRIES: str = "configuration/countries"
FIELD_ENGLISH_NAME: str = "english_name"
SHORT_COUNTRY_NAMES: dict[str, str] = {"US": "USA", "GB": "UK"}
# Renamed when a stored origin lacks something new, so none is served without it.
CACHE_KEY_ORIGIN: str = "origin-with-name"
PARAM_QUERY: str = "query"


@dataclass(frozen=True)
class ShowIdentity:
    """What tells a show from others: its names, and the countries it is from."""

    names: list[str]
    countries: list[str]


def get_show_identity(series_id: int) -> ShowIdentity:
    def fetch() -> dict[str, Any]:
        raw = _tmdb_get(
            f"{ENDPOINT_TV}/{series_id}", {PARAM_APPEND_TO_RESPONSE: ENDPOINT_ALTERNATIVE_TITLES}
        )
        others = (raw.get(ENDPOINT_ALTERNATIVE_TITLES) or {}).get(FIELD_RESULTS_LIST) or []
        names = [raw.get(FIELD_NAME), raw.get(FIELD_ORIGINAL_NAME)]
        names += [other.get(FIELD_ALTERNATIVE_TITLE) for other in others]
        # TMDB also calls "Love Island USA" plain "Love Island": the British one.
        base, country = split_country(raw.get(FIELD_NAME) or "")
        if country is not None:
            names = [name for name in names if name and name.casefold() != base.casefold()]
        return {
            "names": list(dict.fromkeys(name for name in names if name)),
            "countries": _countries_of(raw),
        }

    key = (CACHE_NAMESPACE_DISCOVER, "identity", series_id, config.target_language)
    return ShowIdentity(**_cached(key, fetch))


def _countries_of(raw: dict[str, Any]) -> list[str]:
    return raw.get(FIELD_ORIGIN_COUNTRY) or [
        made[FIELD_COUNTRY_CODE] for made in raw.get(FIELD_PRODUCTION_COUNTRIES) or []
    ]


def get_show_origin(series_id: int) -> ShowOrigin:
    def fetch() -> dict[str, Any]:
        raw = _tmdb_get(f"{ENDPOINT_TV}/{series_id}", {})
        name = raw.get(FIELD_NAME) or ""
        return {
            "name": name,
            "tmdb_id": series_id,
            "countries": _countries_of(raw),
            "original_language": raw.get(FIELD_ORIGINAL_LANGUAGE) or "",
            "shares_name": bool(name) and _is_name_shared(series_id, name),
        }

    key = (CACHE_NAMESPACE_DISCOVER, CACHE_KEY_ORIGIN, series_id, config.target_language)
    known = _cached(key, fetch, expire=config.people_cache_seconds)
    origin = ShowOrigin.model_validate(known)
    if origin.shares_name:
        origin.country = _country_beside(known["name"], origin.countries, _country_names())
    return origin


def _country_names() -> dict[str, str]:
    """TMDB's English names by code, only the short ones while it does not answer."""

    def fetch() -> dict[str, str]:
        # The one TMDB answer that is a list.
        listed: Any = _tmdb_get(ENDPOINT_COUNTRIES, {})
        return {country[FIELD_COUNTRY_CODE]: country[FIELD_ENGLISH_NAME] for country in listed}

    try:
        key = (CACHE_NAMESPACE_DISCOVER, ENDPOINT_COUNTRIES)
        return _cached(key, fetch, expire=config.people_cache_seconds) | SHORT_COUNTRY_NAMES
    except TmdbUnavailableError as error:
        app_logger.warning("No names of countries: %s", error)
        return SHORT_COUNTRY_NAMES


def _country_beside(name: str, codes: list[str], names: dict[str, str]) -> str | None:
    """What to write beside ``name``: nothing for "Love Island USA" from the US,
    nor for a country without a name."""
    if split_country(name)[1] in codes or not all(code in names for code in codes):
        return None
    return ", ".join(names[code] for code in codes) or None


def countries_of_shared_names(shows: Iterable[dict[str, Any]]) -> dict[int, str]:
    """The country by id, of the shows in one list that share a name."""
    by_name: defaultdict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for show in shows:
        by_name[shared_title_key(show.get(FIELD_NAME) or "")][show[FIELD_ID]] = show
    shared = [
        show for key, same in by_name.items() if key and len(same) > 1 for show in same.values()
    ]
    if not shared:
        return {}
    names = _country_names()
    beside = {
        show[FIELD_ID]: _country_beside(show[FIELD_NAME], _countries_of(show), names)
        for show in shared
    }
    return {show_id: country for show_id, country in beside.items() if country}


def _is_name_shared(series_id: int, name: str) -> bool:
    base, _ = split_country(name)
    found = _tmdb_get(ENDPOINT_SEARCH_TV, {PARAM_QUERY: base}).get(FIELD_RESULTS_LIST) or []
    return any(
        other.get(FIELD_ID) != series_id and is_same_title(base, split_country(called)[0])
        for other in found
        for called in (other.get(FIELD_NAME), other.get(FIELD_ORIGINAL_NAME))
        if called
    )


# Episode numbering: TMDB episode groups of type TV and the map one of them
# gives. Cached like discover; groups are edited by the community, rarely.

ENDPOINT_EPISODE_GROUPS: str = "episode_groups"
ENDPOINT_EPISODE_GROUP: str = "episode_group"
TMDB_GROUP_TYPE_TV: int = 6
NUMBERING_AUTO: str = "auto"
NUMBERING_TMDB: str = "tmdb"
CACHE_NAMESPACE_NUMBERING: str = "tmdb_numbering"
FIELD_RESULTS_LIST: str = "results"
FIELD_ID: str = "id"
FIELD_GROUP_TYPE: str = "type"
FIELD_GROUP_COUNT: str = "group_count"


class UnknownEpisodeGroupError(Exception):
    """A group id that is not one of the show's TV-type episode groups."""


def _cached(key: tuple[Any, ...], fetch: Callable[[], Any], *, expire: int | None = None) -> Any:
    cached = app_cache.get(key)
    if cached is not None:
        return cached
    value = fetch()
    app_cache.set(key, value, expire=expire or config.discover_cache_seconds)
    return value


def _tv_groups(series_id: int) -> list[EpisodeGroupInfo]:
    def fetch() -> list[dict[str, Any]]:
        raw = _tmdb_get(f"{ENDPOINT_TV}/{series_id}/{ENDPOINT_EPISODE_GROUPS}", {})
        return [
            EpisodeGroupInfo(
                id=g[FIELD_ID],
                name=g.get(FIELD_NAME) or "",
                group_count=g.get(FIELD_GROUP_COUNT) or 0,
                episode_count=g.get(FIELD_EPISODE_COUNT) or 0,
            ).model_dump()
            for g in raw.get(FIELD_RESULTS_LIST, [])
            if g.get(FIELD_GROUP_TYPE) == TMDB_GROUP_TYPE_TV
        ]

    key = (CACHE_NAMESPACE_NUMBERING, ENDPOINT_EPISODE_GROUPS, series_id, config.target_language)
    return [EpisodeGroupInfo.model_validate(g) for g in _cached(key, fetch)]


def _group_seasons(group_id: str) -> list[GroupSeason]:
    def fetch() -> dict[str, Any]:
        return _tmdb_get(f"{ENDPOINT_TV}/{ENDPOINT_EPISODE_GROUP}/{group_id}", {})

    key = (CACHE_NAMESPACE_NUMBERING, ENDPOINT_EPISODE_GROUP, group_id, config.target_language)
    return parse_group_seasons(_cached(key, fetch))


def get_show_numbering(series_id: int, group: str = NUMBERING_AUTO) -> ShowNumbering:
    """The show's numbering: ``auto`` (the first TV group that qualifies),
    ``tmdb`` (identity), or one of the show's TV group ids (anything else
    raises ``UnknownEpisodeGroupError``, so no caller-supplied id reaches a
    TMDB path unchecked). A named group that does not qualify falls back to
    identity."""
    canonical = get_series_episodes(series_id).episodes
    today = datetime.now(UTC).date()
    if group == NUMBERING_TMDB:
        return identity_numbering(series_id, canonical)
    if group == NUMBERING_AUTO:
        return select_auto(series_id, canonical, _auto_candidates(series_id), today=today)
    listed = next((g for g in _tv_groups(series_id) if g.id == group), None)
    if listed is None:
        raise UnknownEpisodeGroupError(f"{group!r} is not a TV episode group of show {series_id}.")
    numbering = build_numbering(
        series_id,
        canonical,
        _group_seasons(listed.id),
        today=today,
        group_id=listed.id,
        group_name=listed.name,
    )
    return numbering if numbering is not None else identity_numbering(series_id, canonical)


def _auto_candidates(series_id: int) -> Iterator[tuple[str, str, list[GroupSeason]]]:
    """Each TV group with its seasons, fetched lazily; a group TMDB fails to
    return is skipped so it cannot hide a later one that qualifies."""
    for group in _tv_groups(series_id):
        try:
            seasons = _group_seasons(group.id)
        except TmdbUnavailableError as error:
            app_logger.warning("Episode group %s skipped: %s", group.id, error)
            continue
        yield group.id, group.name, seasons


def get_episode_groups(series_id: int) -> EpisodeGroupsResponse:
    """The show's TV-type episode groups and the one auto numbering picks."""
    return EpisodeGroupsResponse(
        tmdb_id=series_id,
        groups=_tv_groups(series_id),
        auto_group_id=get_show_numbering(series_id, NUMBERING_AUTO).group_id,
    )


# Videos: a title's or a season's trailers and teasers, YouTube only. Cached
# like discover; TMDB adds a trailer rarely and the web fetches on click.

ENDPOINT_VIDEOS: str = "videos"
PARAM_INCLUDE_VIDEO_LANGUAGE: str = "include_video_language"
VIDEO_LANGUAGE_SEPARATOR: str = ","
# English is the fallback for a non-English target; ``null`` admits untagged videos.
VIDEO_LANGUAGE_FALLBACK: str = "en"
VIDEO_LANGUAGE_UNTAGGED: str = "null"
VIDEO_SITE_YOUTUBE: str = "YouTube"

FIELD_RESULTS: str = "results"
FIELD_KEY: str = "key"
FIELD_SITE: str = "site"
FIELD_TYPE: str = "type"
FIELD_OFFICIAL: str = "official"
FIELD_PUBLISHED_AT: str = "published_at"
FIELD_VIDEO_LANGUAGE: str = "iso_639_1"

VIDEO_TYPE_BY_TMDB_TYPE: dict[str, VideoType] = {
    "Trailer": VideoType.TRAILER,
    "Teaser": VideoType.TEASER,
}
VIDEO_TYPE_RANK: dict[VideoType, int] = {VideoType.TRAILER: 0, VideoType.TEASER: 1}


def _video_languages() -> str:
    """``include_video_language`` value: target, English, untagged; no repeats."""
    wanted: list[str] = [config.target_language, VIDEO_LANGUAGE_FALLBACK, VIDEO_LANGUAGE_UNTAGGED]
    return VIDEO_LANGUAGE_SEPARATOR.join(dict.fromkeys(wanted))


def _parse_published_at(raw: str | None) -> datetime | None:
    if not raw:
        return None
    parsed: datetime = datetime.fromisoformat(raw)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _to_video(raw: dict[str, Any]) -> Video:
    return Video(
        key=raw[FIELD_KEY],
        name=raw.get(FIELD_NAME) or "",
        type=VIDEO_TYPE_BY_TMDB_TYPE[raw[FIELD_TYPE]],
        official=bool(raw.get(FIELD_OFFICIAL)),
        published_at=_parse_published_at(raw.get(FIELD_PUBLISHED_AT)),
        language=raw.get(FIELD_VIDEO_LANGUAGE) or "",
    )


def _is_wanted_video(raw: dict[str, Any]) -> bool:
    return (
        raw.get(FIELD_SITE) == VIDEO_SITE_YOUTUBE and raw.get(FIELD_TYPE) in VIDEO_TYPE_BY_TMDB_TYPE
    )


def _video_sort_key(video: Video) -> tuple[bool, int, bool, float]:
    """Official first, trailers before teasers, newest first with undated last."""
    published: float = video.published_at.timestamp() if video.published_at else 0.0
    return (not video.official, VIDEO_TYPE_RANK[video.type], video.published_at is None, -published)


def _videos_path(media_type: MediaType, tmdb_id: int, season: int | None) -> str:
    if season is None:
        return f"{TMDB_TYPE_BY_MEDIA_TYPE[media_type]}/{tmdb_id}/{ENDPOINT_VIDEOS}"
    if media_type is not MediaType.SHOW:
        raise ValueError("A season applies to shows only.")
    return f"{ENDPOINT_TV}/{tmdb_id}/{_season_key(season)}/{ENDPOINT_VIDEOS}"


def get_videos(media_type: MediaType, tmdb_id: int, season: int | None = None) -> VideosResponse:
    """YouTube trailers and teasers of a title, or of one season of a show."""
    path: str = _videos_path(media_type, tmdb_id, season)
    key = (
        CACHE_NAMESPACE_DISCOVER,
        ENDPOINT_VIDEOS,
        media_type.value,
        tmdb_id,
        season,
        config.target_language,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return VideosResponse.model_validate(cached)

    data: dict[str, Any] = _tmdb_get(path, {PARAM_INCLUDE_VIDEO_LANGUAGE: _video_languages()})
    videos: list[Video] = [
        _to_video(raw) for raw in data.get(FIELD_RESULTS, []) if _is_wanted_video(raw)
    ]
    result = VideosResponse(videos=sorted(videos, key=_video_sort_key))
    app_cache.set(key, result.model_dump(mode="json"), expire=config.discover_cache_seconds)
    return result
