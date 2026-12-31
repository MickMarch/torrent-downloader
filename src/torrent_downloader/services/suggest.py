"""Names offered while someone is still typing, from one TMDB search page.

TMDB orders a page by how well whole words match, which is of little use for a
half-typed name, so names that begin with the text come first and the most
popular of them on top.
"""

from typing import Any

from medialab_contracts import (
    SUGGESTIONS_MAX,
    MediaType,
    Suggestion,
    SuggestionsResponse,
    SuggestKind,
)

from torrent_downloader.core.cache import app_cache
from torrent_downloader.core.config import config
from torrent_downloader.services.people import (
    ENDPOINT_SEARCH_PERSON,
    FIELD_ID,
    FIELD_MEDIA_TYPE,
    FIELD_NAME,
    FIELD_POPULARITY,
    FIELD_POSTER_PATH,
    FIELD_PROFILE_PATH,
    FIELD_RESULTS,
    MEDIA_TYPE_BY_TMDB_TYPE,
    PARAM_QUERY,
)
from torrent_downloader.services.tmdb import (
    DATE_FIELD_BY_MEDIA_TYPE,
    TITLE_FIELD_BY_MEDIA_TYPE,
    TMDB_TYPE_BY_MEDIA_TYPE,
    YEAR_LENGTH,
    _tmdb_get,
    countries_of_shared_names,
)

# Renamed when a stored list lacks something new, so none is served without it.
CACHE_NAMESPACE_SUGGEST: str = "tmdb_suggest_country"
_ENDPOINT_BY_KIND: dict[SuggestKind, str] = {
    SuggestKind.TITLES: "search/multi",
    SuggestKind.MOVIES: "search/movie",
    SuggestKind.SHOWS: "search/tv",
    SuggestKind.PEOPLE: ENDPOINT_SEARCH_PERSON,
}
# Only the mixed search says what each hit is.
_MEDIA_TYPE_BY_KIND: dict[SuggestKind, MediaType] = {
    SuggestKind.MOVIES: MediaType.MOVIE,
    SuggestKind.SHOWS: MediaType.SHOW,
}
_TMDB_SHOW: str = TMDB_TYPE_BY_MEDIA_TYPE[MediaType.SHOW]
_ARTICLES: tuple[str, ...] = ("the ", "a ", "an ")


def _suggestion(hit: dict[str, Any], kind: SuggestKind) -> Suggestion | None:
    """``None`` for a hit without a name, or a person among titles."""
    if kind is SuggestKind.PEOPLE:
        name = hit.get(FIELD_NAME)
        if not name:
            return None
        return Suggestion(tmdb_id=hit[FIELD_ID], name=name, image_path=hit.get(FIELD_PROFILE_PATH))
    media_type = _MEDIA_TYPE_BY_KIND.get(kind) or MEDIA_TYPE_BY_TMDB_TYPE.get(
        hit.get(FIELD_MEDIA_TYPE) or ""
    )
    if media_type is None:
        return None
    title = hit.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type])
    if not title:
        return None
    return Suggestion(
        media_type=media_type,
        tmdb_id=hit[FIELD_ID],
        name=title,
        year=(hit.get(DATE_FIELD_BY_MEDIA_TYPE[media_type]) or "")[:YEAR_LENGTH] or None,
        image_path=hit.get(FIELD_POSTER_PATH),
    )


def _begins_with(name: str, text: str) -> bool:
    """Whether ``name`` begins with ``text``, with or without its article."""
    folded = name.casefold()
    return folded.startswith(text) or any(
        folded.startswith(article + text) for article in _ARTICLES
    )


def suggest(query: str, kind: SuggestKind) -> SuggestionsResponse:
    """The best few names for ``query``, cached ``cache_expiration_seconds``."""
    text = " ".join(query.split()).casefold()
    key = (CACHE_NAMESPACE_SUGGEST, kind.value, text, config.target_language)
    cached = app_cache.get(key)
    if cached is not None:
        return SuggestionsResponse.model_validate(cached)
    raw = _tmdb_get(_ENDPOINT_BY_KIND[kind], {PARAM_QUERY: text})
    hits = raw.get(FIELD_RESULTS, [])
    found = [
        (suggestion, float(hit.get(FIELD_POPULARITY) or 0))
        for hit in hits
        if (suggestion := _suggestion(hit, kind)) is not None
    ]
    found.sort(key=lambda item: (not _begins_with(item[0].name, text), -item[1]))
    best = [suggestion for suggestion, _ in found[:SUGGESTIONS_MAX]]
    shows = {item.tmdb_id: item for item in best if item.media_type is MediaType.SHOW}
    of_shows = [
        hit
        for hit in hits
        if hit[FIELD_ID] in shows and hit.get(FIELD_MEDIA_TYPE, _TMDB_SHOW) == _TMDB_SHOW
    ]
    for show_id, country in countries_of_shared_names(of_shows).items():
        shows[show_id].country = country
    result = SuggestionsResponse(suggestions=best)
    app_cache.set(key, result.model_dump(mode="json"), expire=config.cache_expiration_seconds)
    return result
