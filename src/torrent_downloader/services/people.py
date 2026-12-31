"""Title detail with credits, person pages and people search from TMDB.

One TMDB call per title (credits appended), per person (combined credits
appended) and per people-search page, each cached. Spec:
docs/specs/title-and-person-pages.md in the workspace.
"""

from __future__ import annotations

from typing import Any

from medialab_contracts import (
    CastMember,
    CrewMember,
    MediaType,
    PeopleSearchResponse,
    PersonCredit,
    PersonDetail,
    PersonHit,
    TitleDetail,
)

from torrent_downloader.core.cache import app_cache
from torrent_downloader.core.config import config
from torrent_downloader.core.logger import app_logger
from torrent_downloader.services.tmdb import (
    APPEND_SEPARATOR,
    DATE_FIELD_BY_MEDIA_TYPE,
    PARAM_APPEND_TO_RESPONSE,
    TITLE_FIELD_BY_MEDIA_TYPE,
    TMDB_TYPE_BY_MEDIA_TYPE,
    YEAR_LENGTH,
    TmdbUnavailableError,
    _tmdb_get,
    countries_of_shared_names,
    get_show_origin,
)

CACHE_NAMESPACE_PEOPLE: str = "tmdb_people"
# Renamed when a stored title lacks something new, so none is served without it.
CACHE_KIND_TITLE: str = "title-with-imdb"
# Versioned so person entries cached before the country existed are not reused.
CACHE_KIND_PERSON: str = "person_v3"
CACHE_KIND_SEARCH: str = "search"

ENDPOINT_PERSON: str = "person"
ENDPOINT_SEARCH_PERSON: str = "search/person"
APPEND_CREDITS: str = "credits"
APPEND_RELEASE_DATES: str = "release_dates"
APPEND_AGGREGATE_CREDITS: str = "aggregate_credits"
APPEND_CONTENT_RATINGS: str = "content_ratings"
APPEND_EXTERNAL_IDS: str = "external_ids"
APPEND_COMBINED_CREDITS: str = "combined_credits"
APPEND_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: APPEND_SEPARATOR.join(
        (APPEND_CREDITS, APPEND_RELEASE_DATES, APPEND_EXTERNAL_IDS)
    ),
    MediaType.SHOW: APPEND_SEPARATOR.join(
        (APPEND_AGGREGATE_CREDITS, APPEND_CONTENT_RATINGS, APPEND_EXTERNAL_IDS)
    ),
}
MEDIA_TYPE_BY_TMDB_TYPE: dict[str, MediaType] = {v: k for k, v in TMDB_TYPE_BY_MEDIA_TYPE.items()}

CERTIFICATION_COUNTRY: str = "US"
FIELD_RESULTS: str = "results"
FIELD_COUNTRY: str = "iso_3166_1"
FIELD_CERTIFICATION: str = "certification"
FIELD_RATING: str = "rating"
FIELD_RELEASE_DATES: str = "release_dates"
FIELD_IMDB_ID: str = "imdb_id"
FIELD_NAME: str = "name"
FIELD_ID: str = "id"
FIELD_JOB: str = "job"
FIELD_JOBS: str = "jobs"
FIELD_CHARACTER: str = "character"
FIELD_ROLES: str = "roles"
FIELD_DEPARTMENT: str = "department"
FIELD_ORDER: str = "order"
FIELD_EPISODE_COUNT: str = "episode_count"
FIELD_TOTAL_EPISODE_COUNT: str = "total_episode_count"
FIELD_PROFILE_PATH: str = "profile_path"
FIELD_MEDIA_TYPE: str = "media_type"
FIELD_GENRE_IDS: str = "genre_ids"
FIELD_KNOWN_FOR: str = "known_for"
FIELD_CAST: str = "cast"
FIELD_CREW: str = "crew"
FIELD_CREATED_BY: str = "created_by"
FIELD_EPISODE_RUN_TIME: str = "episode_run_time"
FIELD_LAST_EPISODE: str = "last_episode_to_air"
FIELD_RUNTIME: str = "runtime"
FIELD_TAGLINE: str = "tagline"
FIELD_OVERVIEW: str = "overview"
FIELD_GENRES: str = "genres"
FIELD_STATUS: str = "status"
FIELD_VOTE_AVERAGE: str = "vote_average"
FIELD_POSTER_PATH: str = "poster_path"
FIELD_BACKDROP_PATH: str = "backdrop_path"
FIELD_ORIGINAL_LANGUAGE: str = "original_language"
FIELD_PRODUCTION_COMPANIES: str = "production_companies"
FIELD_NETWORKS: str = "networks"
FIELD_NUMBER_OF_SEASONS: str = "number_of_seasons"
FIELD_NUMBER_OF_EPISODES: str = "number_of_episodes"
FIELD_BUDGET: str = "budget"
FIELD_REVENUE: str = "revenue"
FIELD_POPULARITY: str = "popularity"
FIELD_BIOGRAPHY: str = "biography"
FIELD_BIRTHDAY: str = "birthday"
FIELD_DEATHDAY: str = "deathday"
FIELD_PLACE_OF_BIRTH: str = "place_of_birth"
FIELD_KNOWN_FOR_DEPARTMENT: str = "known_for_department"
PARAM_QUERY: str = "query"
FIELD_PAGE: str = "page"
FIELD_TOTAL_PAGES: str = "total_pages"
FIELD_TOTAL_RESULTS: str = "total_results"

# Multiple roles or jobs of one person on one show, in a cast or crew entry.
ROLE_JOIN: str = " / "
# Distinct parts of one person on one title in a filmography (acted and produced).
CREDIT_ROLE_JOIN: str = "; "
KNOWN_FOR_LIMIT: int = 3
SHOW_EXECUTIVE_PRODUCERS_SHOWN: int = 3

JOB_CREATOR: str = "Creator"
JOB_EXECUTIVE_PRODUCER: str = "Executive Producer"
JOB_COMPOSER: str = "Original Music Composer"
# Movie key crew, in display order; jobs in one tuple share a slot.
MOVIE_KEY_JOBS: tuple[tuple[str, ...], ...] = (
    ("Director",),
    ("Screenplay", "Writer"),
    ("Novel", "Story"),
    ("Producer",),
    (JOB_COMPOSER,),
    ("Director of Photography",),
)
# TMDB TV genres that mark guest appearances rather than work: Talk, News.
TV_GENRE_TALK: int = 10767
TV_GENRE_NEWS: int = 10763
APPEARANCE_GENRES: frozenset[int] = frozenset({TV_GENRE_TALK, TV_GENRE_NEWS})
# A TV acting credit of at most this many episodes, with no other part on the
# show, is a guest appearance.
GUEST_EPISODE_MAX: int = 2


def _year(raw: dict[str, Any], media_type: MediaType) -> str | None:
    date: str = raw.get(DATE_FIELD_BY_MEDIA_TYPE[media_type]) or ""
    return date[:YEAR_LENGTH] or None


def _names(items: list[dict[str, Any]] | None) -> list[str]:
    return [item[FIELD_NAME] for item in items or [] if item.get(FIELD_NAME)]


def _movie_certification(raw: dict[str, Any]) -> str:
    for country in (raw.get(APPEND_RELEASE_DATES) or {}).get(FIELD_RESULTS, []):
        if country.get(FIELD_COUNTRY) != CERTIFICATION_COUNTRY:
            continue
        for release in country.get(FIELD_RELEASE_DATES, []):
            if release.get(FIELD_CERTIFICATION):
                return str(release[FIELD_CERTIFICATION])
    return ""


def _show_certification(raw: dict[str, Any]) -> str:
    for rating in (raw.get(APPEND_CONTENT_RATINGS) or {}).get(FIELD_RESULTS, []):
        if rating.get(FIELD_COUNTRY) == CERTIFICATION_COUNTRY:
            return str(rating.get(FIELD_RATING) or "")
    return ""


def _crew_member(raw: dict[str, Any], job: str) -> CrewMember:
    return CrewMember(
        person_id=raw[FIELD_ID],
        name=raw.get(FIELD_NAME) or "",
        job=job,
        department=raw.get(FIELD_DEPARTMENT) or "",
        profile_path=raw.get(FIELD_PROFILE_PATH),
    )


def _merge_key_crew(members: list[CrewMember]) -> list[CrewMember]:
    """One entry per person, first slot wins the position, jobs joined."""
    merged: dict[int, CrewMember] = {}
    for member in members:
        existing = merged.get(member.person_id)
        if existing is None:
            merged[member.person_id] = member
        elif member.job not in existing.job.split(ROLE_JOIN):
            existing.job = f"{existing.job}{ROLE_JOIN}{member.job}"
    return list(merged.values())


def _movie_people(
    raw: dict[str, Any],
) -> tuple[list[CrewMember], list[CastMember], list[CrewMember]]:
    credits: dict[str, Any] = raw.get(APPEND_CREDITS) or {}
    crew_raw: list[dict[str, Any]] = credits.get(FIELD_CREW, [])
    key: list[CrewMember] = [
        _crew_member(entry, entry[FIELD_JOB])
        for jobs in MOVIE_KEY_JOBS
        for entry in crew_raw
        if entry.get(FIELD_JOB) in jobs
    ]
    cast = [
        CastMember(
            person_id=entry[FIELD_ID],
            name=entry.get(FIELD_NAME) or "",
            character=entry.get(FIELD_CHARACTER) or "",
            profile_path=entry.get(FIELD_PROFILE_PATH),
            order=entry.get(FIELD_ORDER) or 0,
        )
        for entry in credits.get(FIELD_CAST, [])
    ]
    crew = [_crew_member(entry, entry.get(FIELD_JOB) or "") for entry in crew_raw]
    return _merge_key_crew(key), sorted(cast, key=lambda m: m.order), crew


def _show_people(
    raw: dict[str, Any],
) -> tuple[list[CrewMember], list[CastMember], list[CrewMember]]:
    credits: dict[str, Any] = raw.get(APPEND_AGGREGATE_CREDITS) or {}
    crew = [
        _crew_member(
            entry,
            ROLE_JOIN.join(
                job[FIELD_JOB] for job in entry.get(FIELD_JOBS, []) if job.get(FIELD_JOB)
            ),
        )
        for entry in credits.get(FIELD_CREW, [])
    ]

    def has_job(entry: dict[str, Any], job: str) -> bool:
        return any(j.get(FIELD_JOB) == job for j in entry.get(FIELD_JOBS, []))

    crew_raw: list[dict[str, Any]] = credits.get(FIELD_CREW, [])
    creators: list[dict[str, Any]] = raw.get(FIELD_CREATED_BY) or []
    creator_ids = {creator.get(FIELD_ID) for creator in creators}
    producers = sorted(
        (
            e
            for e in crew_raw
            if has_job(e, JOB_EXECUTIVE_PRODUCER) and e.get(FIELD_ID) not in creator_ids
        ),
        key=lambda e: e.get(FIELD_TOTAL_EPISODE_COUNT) or 0,
        reverse=True,
    )[:SHOW_EXECUTIVE_PRODUCERS_SHOWN]
    key: list[CrewMember] = [_crew_member(c, JOB_CREATOR) for c in creators]
    key += [_crew_member(e, JOB_EXECUTIVE_PRODUCER) for e in producers]
    key += [_crew_member(e, JOB_COMPOSER) for e in crew_raw if has_job(e, JOB_COMPOSER)]
    cast = [
        CastMember(
            person_id=entry[FIELD_ID],
            name=entry.get(FIELD_NAME) or "",
            character=ROLE_JOIN.join(
                r[FIELD_CHARACTER] for r in entry.get(FIELD_ROLES, []) if r.get(FIELD_CHARACTER)
            ),
            profile_path=entry.get(FIELD_PROFILE_PATH),
            order=entry.get(FIELD_ORDER) or 0,
            episode_count=entry.get(FIELD_TOTAL_EPISODE_COUNT),
        )
        for entry in credits.get(FIELD_CAST, [])
    ]
    return _merge_key_crew(key), sorted(cast, key=lambda m: m.order), crew


def _show_runtime(raw: dict[str, Any]) -> int | None:
    runtimes: list[int] = raw.get(FIELD_EPISODE_RUN_TIME) or []
    if runtimes:
        return runtimes[0]
    last: dict[str, Any] = raw.get(FIELD_LAST_EPISODE) or {}
    return last.get(FIELD_RUNTIME)


def _to_title(raw: dict[str, Any], media_type: MediaType) -> TitleDetail:
    is_movie = media_type is MediaType.MOVIE
    key_crew, cast, crew = _movie_people(raw) if is_movie else _show_people(raw)
    return TitleDetail(
        media_type=media_type,
        tmdb_id=raw[FIELD_ID],
        imdb_id=(raw.get(APPEND_EXTERNAL_IDS) or {}).get(FIELD_IMDB_ID) or None,
        title=raw.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type]) or "",
        year=_year(raw, media_type),
        tagline=raw.get(FIELD_TAGLINE) or "",
        overview=raw.get(FIELD_OVERVIEW) or "",
        genres=_names(raw.get(FIELD_GENRES)),
        runtime_minutes=raw.get(FIELD_RUNTIME) if is_movie else _show_runtime(raw),
        status=raw.get(FIELD_STATUS) or "",
        vote_average=raw.get(FIELD_VOTE_AVERAGE) or 0.0,
        certification=_movie_certification(raw) if is_movie else _show_certification(raw),
        poster_path=raw.get(FIELD_POSTER_PATH),
        backdrop_path=raw.get(FIELD_BACKDROP_PATH),
        original_language=raw.get(FIELD_ORIGINAL_LANGUAGE) or "",
        production_companies=_names(raw.get(FIELD_PRODUCTION_COMPANIES)),
        networks=[] if is_movie else _names(raw.get(FIELD_NETWORKS)),
        seasons=None if is_movie else raw.get(FIELD_NUMBER_OF_SEASONS),
        episodes=None if is_movie else raw.get(FIELD_NUMBER_OF_EPISODES),
        budget=(raw.get(FIELD_BUDGET) or 0) if is_movie else 0,
        revenue=(raw.get(FIELD_REVENUE) or 0) if is_movie else 0,
        key_crew=key_crew,
        cast=cast,
        crew=crew,
    )


def get_title_detail(media_type: MediaType, tmdb_id: int) -> TitleDetail:
    """A title with its full credits, and the country of a show that shares its name."""
    detail = _credited_title(media_type, tmdb_id)
    if media_type is MediaType.SHOW:
        try:
            detail.country = get_show_origin(tmdb_id).country
        except TmdbUnavailableError as error:
            app_logger.warning("No origin for show %s: %s", tmdb_id, error)
    return detail


def _credited_title(media_type: MediaType, tmdb_id: int) -> TitleDetail:
    """One TMDB call, cached ``people_cache_seconds``."""
    key = (
        CACHE_NAMESPACE_PEOPLE,
        CACHE_KIND_TITLE,
        media_type.value,
        tmdb_id,
        config.target_language,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return TitleDetail.model_validate(cached)
    raw = _tmdb_get(
        f"{TMDB_TYPE_BY_MEDIA_TYPE[media_type]}/{tmdb_id}",
        {PARAM_APPEND_TO_RESPONSE: APPEND_BY_MEDIA_TYPE[media_type]},
    )
    result = _to_title(raw, media_type)
    app_cache.set(key, result.model_dump(mode="json"), expire=config.people_cache_seconds)
    return result


def _is_appearance(entry: dict[str, Any]) -> bool:
    return bool(APPEARANCE_GENRES & set(entry.get(FIELD_GENRE_IDS) or []))


def _guest_episodes(entry: dict[str, Any], media_type: MediaType, section: str) -> int | None:
    """Episodes of a TV acting part, or None for a part that is never a guest
    one (crew, a movie, or an unknown episode count)."""
    episodes = entry.get(FIELD_EPISODE_COUNT)
    if media_type is MediaType.SHOW and section == FIELD_CAST and isinstance(episodes, int):
        return episodes
    return None


def _person_credits(combined: dict[str, Any]) -> list[PersonCredit]:
    """Cast and crew entries merged per title; talk and news appearances dropped;
    guest TV appearances flagged."""
    merged: dict[tuple[MediaType, int], PersonCredit] = {}
    parts: dict[tuple[MediaType, int], list[str]] = {}
    substantial: set[tuple[MediaType, int]] = set()
    guest_episodes: dict[tuple[MediaType, int], int] = {}
    shows: list[dict[str, Any]] = []
    for section, role_field in ((FIELD_CAST, FIELD_CHARACTER), (FIELD_CREW, FIELD_JOB)):
        for entry in combined.get(section, []):
            media_type = MEDIA_TYPE_BY_TMDB_TYPE.get(entry.get(FIELD_MEDIA_TYPE) or "")
            if media_type is None or _is_appearance(entry):
                continue
            key = (media_type, entry[FIELD_ID])
            if key not in merged:
                merged[key] = PersonCredit(
                    media_type=media_type,
                    tmdb_id=entry[FIELD_ID],
                    title=entry.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type]) or "",
                    year=_year(entry, media_type),
                    poster_path=entry.get(FIELD_POSTER_PATH),
                    overview=entry.get(FIELD_OVERVIEW) or "",
                    vote_average=entry.get(FIELD_VOTE_AVERAGE) or 0.0,
                    popularity=entry.get(FIELD_POPULARITY) or 0.0,
                )
                parts[key] = []
                if media_type is MediaType.SHOW:
                    shows.append(entry)
            episodes = _guest_episodes(entry, media_type, section)
            if episodes is None:
                substantial.add(key)
            else:
                guest_episodes[key] = guest_episodes.get(key, 0) + episodes
            role: str = entry.get(role_field) or ""
            if role and role not in parts[key]:
                parts[key].append(role)
    for show_id, country in countries_of_shared_names(shows).items():
        merged[MediaType.SHOW, show_id].country = country
    for key, credit in merged.items():
        credit.roles = CREDIT_ROLE_JOIN.join(parts[key])
        credit.guest = key not in substantial and guest_episodes.get(key, 0) <= GUEST_EPISODE_MAX
    return list(merged.values())


def get_person_detail(person_id: int) -> PersonDetail:
    """A person and every credit: one TMDB call, cached ``people_cache_seconds``."""
    key = (CACHE_NAMESPACE_PEOPLE, CACHE_KIND_PERSON, person_id, config.target_language)
    cached = app_cache.get(key)
    if cached is not None:
        return PersonDetail.model_validate(cached)
    raw = _tmdb_get(
        f"{ENDPOINT_PERSON}/{person_id}", {PARAM_APPEND_TO_RESPONSE: APPEND_COMBINED_CREDITS}
    )
    result = PersonDetail(
        person_id=raw[FIELD_ID],
        name=raw.get(FIELD_NAME) or "",
        profile_path=raw.get(FIELD_PROFILE_PATH),
        biography=raw.get(FIELD_BIOGRAPHY) or "",
        birthday=raw.get(FIELD_BIRTHDAY),
        deathday=raw.get(FIELD_DEATHDAY),
        place_of_birth=raw.get(FIELD_PLACE_OF_BIRTH),
        known_for_department=raw.get(FIELD_KNOWN_FOR_DEPARTMENT) or "",
        credits=_person_credits(raw.get(APPEND_COMBINED_CREDITS) or {}),
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.people_cache_seconds)
    return result


def _known_for_titles(hit: dict[str, Any]) -> list[str]:
    titles: list[str] = []
    for item in hit.get(FIELD_KNOWN_FOR) or []:
        media_type = MEDIA_TYPE_BY_TMDB_TYPE.get(item.get(FIELD_MEDIA_TYPE) or "")
        title = item.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type]) if media_type else None
        if title:
            titles.append(title)
    return titles[:KNOWN_FOR_LIMIT]


def search_people(query: str, page: int) -> PeopleSearchResponse:
    """One TMDB page of people matching ``query``, cached ``cache_expiration_seconds``."""
    key = (
        CACHE_NAMESPACE_PEOPLE,
        CACHE_KIND_SEARCH,
        query.strip().casefold(),
        page,
        config.target_language,
    )
    cached = app_cache.get(key)
    if cached is not None:
        return PeopleSearchResponse.model_validate(cached)
    raw = _tmdb_get(ENDPOINT_SEARCH_PERSON, {PARAM_QUERY: query.strip(), FIELD_PAGE: page})
    result = PeopleSearchResponse(
        results=[
            PersonHit(
                person_id=hit[FIELD_ID],
                name=hit.get(FIELD_NAME) or "",
                profile_path=hit.get(FIELD_PROFILE_PATH),
                known_for_department=hit.get(FIELD_KNOWN_FOR_DEPARTMENT) or "",
                known_for=_known_for_titles(hit),
            )
            for hit in raw.get(FIELD_RESULTS, [])
        ],
        page=raw.get(FIELD_PAGE) or page,
        total_pages=raw.get(FIELD_TOTAL_PAGES) or 0,
        total_results=raw.get(FIELD_TOTAL_RESULTS) or 0,
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.cache_expiration_seconds)
    return result
