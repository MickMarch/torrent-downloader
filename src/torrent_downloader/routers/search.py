"""Search router: TMDB metadata lookup and qBittorrent plugin torrent search."""

from datetime import date, timedelta
from itertools import chain
from typing import Annotated, Any

import qbittorrentapi
from fastapi import APIRouter, Query, Request
from fastapi import status as fastapi_status
from medialab_contracts import (
    SUGGEST_QUERY_MAX_LENGTH,
    SUGGEST_QUERY_MIN_LENGTH,
    EpisodeGroupsResponse,
    MediaType,
    MissReason,
    NoCandidateResponse,
    PeopleSearchResponse,
    PersonDetail,
    ReleaseQuality,
    SeriesEpisodesResponse,
    ShowNumbering,
    ShowOrigin,
    SuggestionsResponse,
    SuggestKind,
    TitleDetail,
    TorrentSearchProgress,
    TorrentSearchScope,
    VideosResponse,
)
from pydantic import ValidationError

from torrent_downloader.core.config import config
from torrent_downloader.core.constants import PICK_EXCLUDE_MAX, TAG_SEARCH, PickFallback
from torrent_downloader.core.errors import AppException, ErrorCode, NoCandidateError
from torrent_downloader.core.limiter import (
    RATE_LIMIT_DEFAULT,
    RATE_LIMIT_ORIGIN,
    RATE_LIMIT_SEARCH,
    RATE_LIMIT_SUGGEST,
    limiter,
)
from torrent_downloader.core.logger import app_logger
from torrent_downloader.core.settings import SEARCH_TIMEOUT_SETTING_KEY, runtime_settings
from torrent_downloader.schemas.errors import ErrorResponse
from torrent_downloader.schemas.tmdb import (
    TmdbMediaDetailResponse,
    TmdbSearchResponse,
    TmdbSearchResult,
)
from torrent_downloader.schemas.torrents import TorrentResult, TorrentSearchResponse
from torrent_downloader.services.language import annotate_and_filter
from torrent_downloader.services.people import (
    get_person_detail,
    get_title_detail,
    search_people,
)
from torrent_downloader.services.qbittorrent import (
    PICK_RESOLUTION_ORDER,
    SEARCH_CATEGORY_BY_MEDIA_TYPE,
    filter_and_sort_results,
    filter_by_scope,
    filter_by_year,
    get_torrent_client,
    group_by_resolution,
    pick_best,
    request_patterns,
    run_pattern_searches,
    search_progress_for,
    search_queries,
    search_timeout_override,
    search_torrents,
    split_trailing_year,
    union_by_url,
)
from torrent_downloader.services.suggest import suggest
from torrent_downloader.services.title_match import is_title_match, short_country_title
from torrent_downloader.services.tmdb import (
    NUMBERING_AUTO,
    TMDB_FIRST_PAGE,
    TMDB_MAX_PAGE,
    TMDB_TYPE_BY_MEDIA_TYPE,
    TmdbNotFoundError,
    TmdbUnavailableError,
    UnknownEpisodeGroupError,
    countries_of_shared_names,
    extract_media_type,
    extract_title,
    extract_year,
    get_episode_groups,
    get_movie_details,
    get_series_episodes,
    get_show_identity,
    get_show_numbering,
    get_show_origin,
    get_tv_details,
    get_videos,
    search_tmdb_multi,
)

router = APIRouter(prefix="/search", tags=[TAG_SEARCH])

# A pick's seeder floor; 0 means the pipeline's configured minimum is the only floor.
MIN_SEEDERS_FLOOR: int = 0
WHOLE_SERIES_SEASONS_MIN: int = 2
UPLOAD_BEFORE_AIR_MARGIN = timedelta(days=2)
"""Time zones and early releases; anything older cannot be that episode."""
# A per-request pick timeout is bounded like the setting it overrides.
_SEARCH_TIMEOUT_SPEC = runtime_settings.spec(SEARCH_TIMEOUT_SETTING_KEY)


_SEARCH_ERROR_RESPONSES = {
    403: {"model": ErrorResponse, "description": "Missing or invalid API key."},
    422: {"model": ErrorResponse, "description": "Missing or invalid query parameter."},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded."},
}
_TMDB_ERROR_RESPONSES = {
    **_SEARCH_ERROR_RESPONSES,
    503: {"model": ErrorResponse, "description": "TMDB unconfigured or unavailable."},
}
_TMDB_LOOKUP_ERROR_RESPONSES = {
    **_TMDB_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "TMDB has no such title or person."},
}
PEOPLE_QUERY_MIN_LENGTH: int = 1


def _tmdb_error(error: TmdbUnavailableError) -> AppException:
    """404 for a title or person TMDB does not have, else the usual 503."""
    if isinstance(error, TmdbNotFoundError):
        return AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TMDB_NOT_FOUND,
            detail="TMDB has no such title or person.",
        )
    return _tmdb_unavailable(error)


def _tmdb_unavailable(error: TmdbUnavailableError) -> AppException:
    """The 503 every TMDB-backed route raises when TMDB cannot answer."""
    app_logger.warning(f"TMDB request failed: {error}")
    return AppException(
        status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ErrorCode.TMDB_UNAVAILABLE,
        detail="TMDB is unavailable.",
    )


@router.get(
    "/tmdb",
    response_model=TmdbSearchResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns formatted TMDB metadata for dispatcher selection.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_search_tmdb(request: Request, query: str) -> TmdbSearchResponse:
    """Query TMDB for movies and TV shows matching the search string."""
    try:
        raw_results: list[dict[str, Any]] = search_tmdb_multi(query)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error
    tmdb_show = TMDB_TYPE_BY_MEDIA_TYPE[MediaType.SHOW]
    countries = countries_of_shared_names(
        item for item in raw_results if extract_media_type(item) == tmdb_show
    )
    formatted_results: list[TmdbSearchResult] = [
        TmdbSearchResult(
            tmdb_id=item["id"],
            title=extract_title(item),
            year=extract_year(item),
            media_type=extract_media_type(item),
            overview=item.get("overview", ""),
            vote_average=item.get("vote_average", 0.0),
            poster_path=item.get("poster_path"),
            country=countries.get(item["id"]) if extract_media_type(item) == tmdb_show else None,
        )
        for item in raw_results
    ]
    return TmdbSearchResponse(status="success", message="", data=formatted_results)


@router.get(
    "/torrents",
    response_model=TorrentSearchResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns torrents grouped by resolution.",
    responses={
        **_SEARCH_ERROR_RESPONSES,
        503: {"model": ErrorResponse, "description": "qBittorrent client unavailable."},
    },
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_search_torrents(
    request: Request,
    query: str,
    media_type: MediaType,
    season: int | None = None,
    episode: int | None = None,
    alt_query: str | None = None,
    title: str | None = None,
    year: int | None = None,
) -> TorrentSearchResponse:
    """Search for torrents via qBittorrent plugins and return results grouped by resolution.

    ``media_type`` is required. For shows, an optional ``season`` (and ``episode``)
    targets the search at a specific season/episode instead of the show as a whole.
    ``alt_query`` is a second spelling of the same title (what the user typed,
    when TMDB's canonical title differs from release names); its results are
    unioned with the primary query's. With ``title`` (and ``year``), each result
    says in ``titleMatch`` whether its name is for that title or the alternate
    spelling; nothing is dropped.
    """
    try:
        scope: TorrentSearchScope = TorrentSearchScope(
            media_type=media_type, season=season, episode=episode
        )
    except ValidationError as error:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="Invalid season/episode combination for the requested media type.",
        ) from error

    grouped: dict[str, list[TorrentResult]] = _search_grouped(query, alt_query, scope)
    if title:
        titles: list[str] = [title, *_bare_titles(alt_query)]
        for result in chain.from_iterable(grouped.values()):
            result.titleMatch = is_title_match(result.fileName, titles, year, media_type)
    return TorrentSearchResponse(status="success", message="", data=grouped)


@router.get(
    "/torrents/progress",
    response_model=TorrentSearchProgress,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Where the torrent search for these parameters stands.",
    responses=_SEARCH_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_search_progress(
    request: Request,
    query: str,
    media_type: MediaType,
    season: int | None = None,
    episode: int | None = None,
    alt_query: str | None = None,
) -> TorrentSearchProgress:
    """Patterns done out of total, results so far, elapsed and timeout for
    the search ``/torrents`` would run with the same parameters. Read from
    the in-process registry and the pattern cache; qBittorrent is not called,
    so it is cheap to poll."""
    try:
        scope: TorrentSearchScope = TorrentSearchScope(
            media_type=media_type, season=season, episode=episode
        )
    except ValidationError as error:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="Invalid season/episode combination for the requested media type.",
        ) from error
    return search_progress_for(query, alt_query, scope)


@router.get(
    "/torrents/pick",
    response_model=TorrentResult,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Runs a movie, season or episode search and returns the release the pick rule chooses.",
    responses={
        **_SEARCH_ERROR_RESPONSES,
        404: {
            "model": NoCandidateResponse,
            "description": "No release satisfies the pick rule, and the nearest miss.",
        },
        503: {"model": ErrorResponse, "description": "qBittorrent client unavailable."},
    },
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_pick_torrent(
    request: Request,
    query: str,
    resolution: str,
    media_type: MediaType = MediaType.SHOW,
    season: int | None = None,
    episode: int | None = None,
    min_seeders: int | None = Query(default=None, ge=MIN_SEEDERS_FLOOR),
    alt_query: str | None = None,
    timeout_seconds: int | None = Query(
        default=None, ge=_SEARCH_TIMEOUT_SPEC.min, le=_SEARCH_TIMEOUT_SPEC.max
    ),
    absolute: int | None = Query(default=None, ge=1),
    prefer_multi_audio: bool = False,
    quality: ReleaseQuality = ReleaseQuality.HOME,
    title: str | None = None,
    year: int | None = None,
    fallback: bool | None = None,
    exclude: Annotated[list[str], Query(max_length=PICK_EXCLUDE_MAX)] = [],  # noqa: B006
    tmdb_id: int | None = None,
    aired: date | None = None,
    whole_series_of: int | None = Query(default=None, ge=WHOLE_SERIES_SEASONS_MIN),
    lower_quality: bool = False,
    any_seeders: bool = False,
) -> TorrentResult:
    """The same search as ``/torrents`` for one episode, one season's pack
    when ``episode`` is unset, or a movie when ``media_type`` is ``movie``,
    reduced to a single release by ``pick_best``. A show needs ``season``.
    ``resolution`` is one of the pick buckets; ``min_seeders`` defaults to
    the configured minimum; ``timeout_seconds`` makes this one search wait
    longer than the configured timeout and skip the cache. For an episode,
    ``absolute`` also searches and accepts the fansub absolute form;
    ``prefer_multi_audio`` ranks dual or multi audio releases first.
    ``quality=capture`` takes only cinema recordings and screeners, which are
    refused otherwise. With ``title`` (and ``year``) a release of another title
    is refused, and so is a movie release that names no year. ``fallback``
    overrides ``pick_resolution_fallback`` for this pick. ``exclude`` leaves
    out copies that failed before, each by its info-hash or its release name.
    With ``tmdb_id`` beside ``title``, a show also goes by its other names, and a
    release that names a country it is not from is refused. ``aired`` refuses
    what was uploaded well before that day. ``whole_series_of`` asks for one
    release with all of a show's seasons, of which there are that many.
    ``lower_quality`` also takes what is below every bucket or names no resolution.
    The configured minimum of seeders is a floor under ``min_seeders``, unless
    ``any_seeders`` takes what lists at least one when nothing else does. A 404 says
    with ``reason`` what was nearest to being taken.
    """
    if resolution not in PICK_RESOLUTION_ORDER:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail=f"resolution must be one of: {', '.join(PICK_RESOLUTION_ORDER)}.",
        )
    if whole_series_of is not None and (media_type is MediaType.MOVIE or season is not None):
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="A whole series is a show without a season.",
        )
    if media_type is MediaType.SHOW and season is None and whole_series_of is None:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="A show pick needs a season.",
        )
    try:
        scope: TorrentSearchScope = TorrentSearchScope(
            media_type=media_type, season=season, episode=episode
        )
    except ValidationError as error:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="Invalid season/episode.",
        ) from error

    titles: list[str] = [title] if title else []
    countries: list[str] = []
    if title and tmdb_id is not None and media_type is MediaType.SHOW:
        try:
            identity = get_show_identity(tmdb_id)
        except TmdbUnavailableError as error:
            # Also for an unknown show: a 404 here means "no release found".
            raise _tmdb_unavailable(error) from error
        titles += identity.names
        countries = identity.countries
    lower: bool = config.pick_resolution_fallback is PickFallback.LOWER

    floor: int = config.minimum_seeders

    def search_and_pick(query: str, alt_query: str | None) -> TorrentResult | MissReason:
        token = search_timeout_override.set(timeout_seconds)
        try:
            grouped: dict[str, list[TorrentResult]] = _search_grouped(
                query,
                alt_query,
                scope,
                absolute if episode is not None else None,
                # What has too few is left out below, where that is a reason.
                minimum_seeders=0,
            )
        finally:
            search_timeout_override.reset(token)
        if title:
            for result in chain.from_iterable(grouped.values()):
                result.titleMatch = is_title_match(
                    result.fileName,
                    titles,
                    year,
                    media_type,
                    needs_year=year is not None,
                    countries=countries,
                )
        return pick_best(
            grouped,
            season=season,
            episode=episode,
            resolution=resolution,
            min_seeders=max(floor, min_seeders or 0),
            fallback=lower if fallback is None else fallback,
            absolute=absolute,
            prefer_multi_audio=prefer_multi_audio,
            quality=quality,
            exclude=exclude,
            not_before=aired - UPLOAD_BEFORE_AIR_MARGIN if aired is not None else None,
            whole_series_of=whole_series_of,
            lower_quality=lower_quality,
            any_seeders=any_seeders,
        )

    picked = search_and_pick(query, alt_query)
    enough = max(floor, min_seeders or 0)
    is_poor = isinstance(picked, MissReason) or picked.nbSeeders < enough
    if is_poor and title and media_type is MediaType.SHOW:
        # A second search only when needed: each one takes the whole timeout.
        short = short_country_title(title)
        if short:
            first = picked
            try:
                picked = search_and_pick(short, None)
            except AppException:
                if isinstance(first, MissReason):
                    raise
                return first
            if isinstance(first, MissReason):
                if isinstance(picked, MissReason):
                    picked = min(first, picked, key=list(MissReason).index)
            elif isinstance(picked, MissReason) or picked.nbSeeders < enough:
                # Neither has enough, and the first has the whole title.
                picked = first
    if isinstance(picked, MissReason):
        raise NoCandidateError(picked)
    return picked


def _search_grouped(
    query: str,
    alt_query: str | None,
    scope: TorrentSearchScope,
    absolute: int | None = None,
    minimum_seeders: int | None = None,
) -> dict[str, list[TorrentResult]]:
    """The full torrent search for a scope, grouped by resolution: the primary
    query, the alternate spelling when it differs, and for movies the bare-title
    pass, unioned by URL. Raises 503 when qBittorrent is unreachable."""
    client: qbittorrentapi.Client | None = get_torrent_client()
    if not client:
        raise AppException(
            status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
            code=ErrorCode.QB_UNAVAILABLE,
            detail="qBittorrent client unavailable.",
        )

    queries: list[str] = search_queries(query, alt_query)
    _prefetch_patterns(client, queries, scope, absolute)
    batches: list[list[dict[str, Any]]] = []
    for q in queries:
        batches.append(_search_pipeline(client, q, scope, absolute, minimum_seeders))
        if scope.media_type is MediaType.MOVIE:
            batches.append(_movie_bare_title_pass(client, q, scope, minimum_seeders))
    # Each batch is ordered; the union is not, so exact scope matches and then
    # seeders are ranked once more across every spelling.
    union: list[dict[str, Any]] = sorted(
        union_by_url(batches), key=lambda r: r.get("nbSeeders", 0), reverse=True
    )
    scoped_results: list[dict[str, Any]] = filter_by_scope(union, scope)
    return {
        resolution: [TorrentResult(**item, resolution=resolution) for item in items]
        for resolution, items in group_by_resolution(scoped_results).items()
    }


def _bare_titles(query: str | None) -> list[str]:
    """``query`` as typed and, when it ends in a year, without it."""
    if not query:
        return []
    split = split_trailing_year(query)
    return [query] if split is None else [query, split[0]]


def _prefetch_patterns(
    client: qbittorrentapi.Client,
    queries: list[str],
    scope: TorrentSearchScope,
    absolute: int | None = None,
) -> None:
    """Runs every pattern the pipeline will ask for in one concurrent batch, so
    the sequential passes below all hit the cache."""
    patterns: list[str] = request_patterns(queries, scope, absolute)
    run_pattern_searches(client, patterns, SEARCH_CATEGORY_BY_MEDIA_TYPE[scope.media_type])


def _search_pipeline(
    client: qbittorrentapi.Client,
    query: str,
    scope: TorrentSearchScope,
    absolute: int | None = None,
    minimum_seeders: int | None = None,
) -> list[dict[str, Any]]:
    raw_results: list[dict[str, Any]] = search_torrents(client, query, scope, absolute)
    processed_results: list[dict[str, Any]] = filter_and_sort_results(raw_results, minimum_seeders)
    language_results: list[dict[str, Any]] = annotate_and_filter(
        processed_results,
        target_code=config.target_language,
        policy=config.audio_language_filter,
    )
    return filter_by_scope(language_results, scope)


def _movie_bare_title_pass(
    client: qbittorrentapi.Client,
    query: str,
    scope: TorrentSearchScope,
    minimum_seeders: int | None = None,
) -> list[dict[str, Any]]:
    """Some plugins answer only the bare title, others only "Title YYYY", so a
    movie always searches both; bare-title hits count only when PTN dates
    them to the requested year."""
    split = split_trailing_year(query)
    if split is None:
        return []
    title, year = split
    app_logger.info(f"Also searching '{title}' filtered to year {year}.")
    return filter_by_year(_search_pipeline(client, title, scope, None, minimum_seeders), year)


@router.get(
    "/tmdb/movie/{movie_id}",
    response_model=TmdbMediaDetailResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns full TMDB details for a movie by ID.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_movie_details(request: Request, movie_id: int) -> TmdbMediaDetailResponse:
    """Fetch detailed movie metadata from TMDB by movie ID."""
    try:
        raw: dict[str, Any] = get_movie_details(movie_id)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error
    if not raw:
        return TmdbMediaDetailResponse(status="error", message="Movie not found.", data=None)
    return TmdbMediaDetailResponse(status="success", message="", data=raw)


@router.get(
    "/tmdb/show/{series_id}",
    response_model=TmdbMediaDetailResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns full TMDB details for a TV series by ID.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_tv_details(request: Request, series_id: int) -> TmdbMediaDetailResponse:
    """Fetch detailed TV series metadata from TMDB by series ID."""
    try:
        raw: dict[str, Any] = get_tv_details(series_id)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error
    if not raw:
        return TmdbMediaDetailResponse(status="error", message="TV series not found.", data=None)
    return TmdbMediaDetailResponse(status="success", message="", data=raw)


@router.get(
    "/tmdb/show/{series_id}/episodes",
    response_model=SeriesEpisodesResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns every season and episode of a TV series by ID.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_series_episodes(request: Request, series_id: int) -> SeriesEpisodesResponse:
    """Seasons and episodes (specials excluded), the next episode to air and the show status."""
    try:
        return get_series_episodes(series_id)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/tmdb/show/{series_id}/origin",
    response_model=ShowOrigin,
    status_code=fastapi_status.HTTP_200_OK,
    summary="A series' countries and original language, and whether another has its name.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_ORIGIN)
def api_get_show_origin(request: Request, series_id: int) -> ShowOrigin:
    try:
        return get_show_origin(series_id)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/tmdb/show/{series_id}/episode-groups",
    response_model=EpisodeGroupsResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="TMDB episode groups of type TV for a series, and the one auto numbering uses.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_episode_groups(request: Request, series_id: int) -> EpisodeGroupsResponse:
    try:
        return get_episode_groups(series_id)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/tmdb/show/{series_id}/numbering",
    response_model=ShowNumbering,
    status_code=fastapi_status.HTTP_200_OK,
    summary="A series' map from TMDB numbering to release-season and absolute numbers.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_show_numbering(
    request: Request, series_id: int, group: str = NUMBERING_AUTO
) -> ShowNumbering:
    """``group`` is ``auto``, ``tmdb`` or one of the show's TV episode group ids."""
    try:
        return get_show_numbering(series_id, group)
    except UnknownEpisodeGroupError as error:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail=str(error),
        ) from error
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/tmdb/{media_type}/{tmdb_id}/videos",
    response_model=VideosResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns the YouTube trailers and teasers of a title or a season.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_videos(
    request: Request, media_type: MediaType, tmdb_id: int, season: int | None = None
) -> VideosResponse:
    """Trailers and teasers, official first; ``season`` narrows a show to one season."""
    if media_type is MediaType.MOVIE and season is not None:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="A season applies to shows only.",
        )
    try:
        return get_videos(media_type, tmdb_id, season=season)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/tmdb/suggest",
    response_model=SuggestionsResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="The best few names for a half-typed title or person.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SUGGEST)
def api_suggest(
    request: Request,
    query: str = Query(max_length=SUGGEST_QUERY_MAX_LENGTH),
    kind: SuggestKind = SuggestKind.TITLES,
) -> SuggestionsResponse:
    """Titles, one kind of title, or people."""
    if len(query.strip()) < SUGGEST_QUERY_MIN_LENGTH:
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail=f"Type at least {SUGGEST_QUERY_MIN_LENGTH} characters.",
        )
    try:
        return suggest(query, kind)
    except TmdbUnavailableError as error:
        raise _tmdb_error(error) from error


@router.get(
    "/tmdb/people",
    response_model=PeopleSearchResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns one TMDB page of people matching a name.",
    responses=_TMDB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_search_people(
    request: Request,
    query: str = Query(min_length=PEOPLE_QUERY_MIN_LENGTH),
    page: int = Query(default=TMDB_FIRST_PAGE, ge=TMDB_FIRST_PAGE, le=TMDB_MAX_PAGE),
) -> PeopleSearchResponse:
    """People by name, with up to three titles each is known for."""
    if not query.strip():
        raise AppException(
            status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.INVALID_INPUT,
            detail="A name to search for is required.",
        )
    try:
        return search_people(query, page)
    except TmdbUnavailableError as error:
        raise _tmdb_error(error) from error


@router.get(
    "/tmdb/person/{person_id}",
    response_model=PersonDetail,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns a person and every movie and show they worked on.",
    responses=_TMDB_LOOKUP_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_person(request: Request, person_id: int) -> PersonDetail:
    """A person with their credits merged per title, talk and news dropped."""
    try:
        return get_person_detail(person_id)
    except TmdbUnavailableError as error:
        raise _tmdb_error(error) from error


@router.get(
    "/tmdb/{media_type}/{tmdb_id}/full",
    response_model=TitleDetail,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns a title with its details, key crew, cast and crew.",
    responses=_TMDB_LOOKUP_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_get_title_full(request: Request, media_type: MediaType, tmdb_id: int) -> TitleDetail:
    """One cached TMDB call with credits appended."""
    try:
        return get_title_detail(media_type, tmdb_id)
    except TmdbUnavailableError as error:
        raise _tmdb_error(error) from error
