"""Discover router: trending and popular-by-genre titles and genre lists from TMDB."""

from fastapi import APIRouter, Query, Request
from fastapi import status as fastapi_status
from medialab_contracts import (
    DiscoverList,
    DiscoverResponse,
    GenresResponse,
    MediaType,
    MovieAvailability,
)

from torrent_downloader.core.constants import TAG_DISCOVER
from torrent_downloader.core.errors import AppException, ErrorCode
from torrent_downloader.core.limiter import RATE_LIMIT_SEARCH, limiter
from torrent_downloader.core.logger import app_logger
from torrent_downloader.schemas.errors import ErrorResponse
from torrent_downloader.services.discover_lists import QUERIES
from torrent_downloader.services.tmdb import (
    TMDB_FIRST_PAGE,
    TMDB_MAX_PAGE,
    TmdbNotFoundError,
    TmdbUnavailableError,
    get_discover,
    get_discover_list,
    get_genres,
    get_movie_availability,
    get_recommendations,
)

router = APIRouter(prefix="/discover", tags=[TAG_DISCOVER])

RECOMMENDATIONS_MIN_LIMIT: int = 1
_LIST_QUERY = Query(default=None, alias="list")

_DISCOVER_ERROR_RESPONSES = {
    403: {"model": ErrorResponse, "description": "Missing or invalid API key."},
    422: {"model": ErrorResponse, "description": "Invalid media type or query parameter."},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded."},
    503: {"model": ErrorResponse, "description": "TMDB unconfigured or unavailable."},
}


def _tmdb_unavailable(error: TmdbUnavailableError) -> AppException:
    app_logger.warning(f"Discover request failed: {error}")
    return AppException(
        status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ErrorCode.TMDB_UNAVAILABLE,
        detail="TMDB is unavailable.",
    )


def _require_list(media_type: MediaType, listing: DiscoverList, *, alone: bool) -> None:
    if not alone:
        detail = "A list goes with neither a genre nor released."
    elif listing is not DiscoverList.TRENDING and listing not in QUERIES[media_type]:
        detail = f"There is no {listing.value} list for a {media_type.value}."
    else:
        return
    raise AppException(
        status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ErrorCode.INVALID_INPUT,
        detail=detail,
    )


@router.get(
    "/{media_type}",
    response_model=DiscoverResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns trending titles, a list, or the most popular in a genre or already released.",
    responses=_DISCOVER_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_discover(
    request: Request,
    media_type: MediaType,
    genre: int | None = None,
    page: int = Query(default=TMDB_FIRST_PAGE, ge=TMDB_FIRST_PAGE, le=TMDB_MAX_PAGE),
    released: bool = False,
    listing: DiscoverList | None = _LIST_QUERY,
) -> DiscoverResponse:
    """One TMDB page: trending this week without ``genre``, popular in ``genre``
    with it. ``released`` replaces trending with the most popular titles
    already out at home (digital or physical for movies, aired for shows). ``list`` is one of the
    lists that are not a genre, in season or not, and goes with neither."""
    if listing is not None:
        _require_list(media_type, listing, alone=genre is None and not released)
    try:
        if listing is not None:
            return get_discover_list(media_type, listing, page=page)
        return get_discover(media_type, genre=genre, page=page, released=released)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/{media_type}/recommendations/{tmdb_id}",
    response_model=DiscoverResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns TMDB's recommendations for a title.",
    responses=_DISCOVER_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_discover_recommendations(
    request: Request,
    media_type: MediaType,
    tmdb_id: int,
    released: bool = False,
    limit: int | None = Query(default=None, ge=RECOMMENDATIONS_MIN_LIMIT),
) -> DiscoverResponse:
    """TMDB's first page of recommendations, in its order; ``released`` keeps
    only titles out at home, ``limit`` caps the list."""
    try:
        return get_recommendations(media_type, tmdb_id, released=released, limit=limit)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/movie/{tmdb_id}/availability",
    response_model=MovieAvailability,
    status_code=fastapi_status.HTTP_200_OK,
    summary="When a movie is in cinemas and out at home, the earliest in any region.",
    responses={
        **_DISCOVER_ERROR_RESPONSES,
        404: {"model": ErrorResponse, "description": "TMDB has no such movie."},
    },
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_movie_availability(request: Request, tmdb_id: int) -> MovieAvailability:
    """TMDB's cinema and home release dates; ``null`` for one it does not have."""
    try:
        return get_movie_availability(tmdb_id)
    except TmdbNotFoundError as error:
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TMDB_NOT_FOUND,
            detail="TMDB has no such movie.",
        ) from error
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error


@router.get(
    "/{media_type}/genres",
    response_model=GenresResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns TMDB's genre list for the media type, and today's other lists.",
    responses=_DISCOVER_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_SEARCH)
def api_discover_genres(request: Request, media_type: MediaType) -> GenresResponse:
    """Genre ids and names, usable as ``genre`` on the discover route."""
    try:
        return get_genres(media_type)
    except TmdbUnavailableError as error:
        raise _tmdb_unavailable(error) from error
