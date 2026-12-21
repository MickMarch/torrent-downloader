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
from torrent_downloader.services.tmdb import (
    APPEND_SEPARATOR,
    DATE_FIELD_BY_MEDIA_TYPE,
    PARAM_APPEND_TO_RESPONSE,
    TITLE_FIELD_BY_MEDIA_TYPE,
    TMDB_TYPE_BY_MEDIA_TYPE,
    YEAR_LENGTH,
    _tmdb_get,
)

CACHE_NAMESPACE_PEOPLE: str = "tmdb_people"
CACHE_KIND_TITLE: str = "title"
CACHE_KIND_PERSON: str = "person"
CACHE_KIND_SEARCH: str = "search"

ENDPOINT_PERSON: str = "person"
ENDPOINT_SEARCH_PERSON: str = "search/person"
APPEND_CREDITS: str = "credits"
APPEND_RELEASE_DATES: str = "release_dates"
APPEND_AGGREGATE_CREDITS: str = "aggregate_credits"
APPEND_CONTENT_RATINGS: str = "content_ratings"
APPEND_COMBINED_CREDITS: str = "combined_credits"
APPEND_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: APPEND_SEPARATOR.join((APPEND_CREDITS, APPEND_RELEASE_DATES)),
    MediaType.SHOW: APPEND_SEPARATOR.join((APPEND_AGGREGATE_CREDITS, APPEND_CONTENT_RATINGS)),
}
MEDIA_TYPE_BY_TMDB_TYPE: dict[str, MediaType] = {v: k for k, v in TMDB_TYPE_BY_MEDIA_TYPE.items()}

CERTIFICATION_COUNTRY: str = "US"
FIELD_RESULTS: str = "results"
FIELD_COUNTRY: str = "iso_3166_1"
FIELD_CERTIFICATION: str = "certification"
FIELD_RATING: str = "rating"
FIELD_RELEASE_DATES: str = "release_dates"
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

# Multiple roles or jobs of one person on one show, in a cast or crew entry.
ROLE_JOIN: str = " / "
# Distinct parts of one person on one title in a filmography (acted and produced).
CREDIT_ROLE_JOIN: str = "; "
KEY_CREW_JOB_JOIN: str = ", "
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
        elif member.job not in existing.job.split(KEY_CREW_JOB_JOIN):
            existing.job = f"{existing.job}{KEY_CREW_JOB_JOIN}{member.job}"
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
    producers = sorted(
        (e for e in crew_raw if has_job(e, JOB_EXECUTIVE_PRODUCER)),
        key=lambda e: e.get(FIELD_TOTAL_EPISODE_COUNT) or 0,
        reverse=True,
    )[:SHOW_EXECUTIVE_PRODUCERS_SHOWN]
    key: list[CrewMember] = [_crew_member(c, JOB_CREATOR) for c in raw.get("created_by") or []]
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
    runtimes: list[int] = raw.get("episode_run_time") or []
    if runtimes:
        return runtimes[0]
    last: dict[str, Any] = raw.get("last_episode_to_air") or {}
    return last.get("runtime")


def _to_title(raw: dict[str, Any], media_type: MediaType) -> TitleDetail:
    is_movie = media_type is MediaType.MOVIE
    key_crew, cast, crew = _movie_people(raw) if is_movie else _show_people(raw)
    return TitleDetail(
        media_type=media_type,
        tmdb_id=raw[FIELD_ID],
        title=raw.get(TITLE_FIELD_BY_MEDIA_TYPE[media_type]) or "",
        year=_year(raw, media_type),
        tagline=raw.get("tagline") or "",
        overview=raw.get("overview") or "",
        genres=_names(raw.get("genres")),
        runtime_minutes=raw.get("runtime") if is_movie else _show_runtime(raw),
        status=raw.get("status") or "",
        vote_average=raw.get("vote_average") or 0.0,
        certification=_movie_certification(raw) if is_movie else _show_certification(raw),
        poster_path=raw.get("poster_path"),
        backdrop_path=raw.get("backdrop_path"),
        original_language=raw.get("original_language") or "",
        production_companies=_names(raw.get("production_companies")),
        networks=[] if is_movie else _names(raw.get("networks")),
        seasons=None if is_movie else raw.get("number_of_seasons"),
        episodes=None if is_movie else raw.get("number_of_episodes"),
        budget=(raw.get("budget") or 0) if is_movie else 0,
        revenue=(raw.get("revenue") or 0) if is_movie else 0,
        key_crew=key_crew,
        cast=cast,
        crew=crew,
    )


def get_title_detail(media_type: MediaType, tmdb_id: int) -> TitleDetail:
    """A title with its full credits: one TMDB call, cached ``people_cache_seconds``."""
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


def _person_credits(combined: dict[str, Any]) -> list[PersonCredit]:
    """Cast and crew entries merged per title; talk and news appearances dropped."""
    merged: dict[tuple[MediaType, int], PersonCredit] = {}
    parts: dict[tuple[MediaType, int], list[str]] = {}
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
                    poster_path=entry.get("poster_path"),
                    overview=entry.get("overview") or "",
                    vote_average=entry.get("vote_average") or 0.0,
                    popularity=entry.get("popularity") or 0.0,
                )
                parts[key] = []
            role: str = entry.get(role_field) or ""
            if role and role not in parts[key]:
                parts[key].append(role)
    for key, credit in merged.items():
        credit.roles = CREDIT_ROLE_JOIN.join(parts[key])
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
        biography=raw.get("biography") or "",
        birthday=raw.get("birthday"),
        deathday=raw.get("deathday"),
        place_of_birth=raw.get("place_of_birth"),
        known_for_department=raw.get("known_for_department") or "",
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
    raw = _tmdb_get(ENDPOINT_SEARCH_PERSON, {"query": query.strip(), "page": page})
    result = PeopleSearchResponse(
        results=[
            PersonHit(
                person_id=hit[FIELD_ID],
                name=hit.get(FIELD_NAME) or "",
                profile_path=hit.get(FIELD_PROFILE_PATH),
                known_for_department=hit.get("known_for_department") or "",
                known_for=_known_for_titles(hit),
            )
            for hit in raw.get(FIELD_RESULTS, [])
        ],
        page=raw.get("page") or page,
        total_pages=raw.get("total_pages") or 0,
        total_results=raw.get("total_results") or 0,
    )
    app_cache.set(key, result.model_dump(mode="json"), expire=config.cache_expiration_seconds)
    return result
