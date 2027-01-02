"""qBittorrent Web API client: connection, transfer management, and plugin-based search."""

import re
import threading
import time
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any

import qbittorrentapi
from medialab_contracts import (
    CREDENTIAL_QB_API_KEY,
    PICK_RESOLUTIONS,
    MediaType,
    MissReason,
    ReleaseQuality,
    TorrentSearchProgress,
    TorrentSearchScope,
)
from qbittorrentapi.exceptions import APIConnectionError, Forbidden403Error, NotFound404Error

from torrent_downloader.core.cache import app_cache
from torrent_downloader.core.config import config
from torrent_downloader.core.constants import MAGNET_HASH_PATTERN
from torrent_downloader.core.credentials import credentials
from torrent_downloader.core.logger import app_logger
from torrent_downloader.schemas.torrents import TorrentResult
from torrent_downloader.schemas.transfers import TransferInfo
from torrent_downloader.services.numbering import (
    parse_absolute_episode,
    strip_release_version,
)
from torrent_downloader.services.release_name import parse_release_name
from torrent_downloader.services.search_progress import search_progress
from torrent_downloader.services.title_match import says_complete_series

search_timeout_override: ContextVar[int | None] = ContextVar(
    "search_timeout_override", default=None
)
"""A per-request search timeout, set by a route for the span of one search.
When set, patterns are run fresh rather than served from the cache, since a
caller asking for a longer wait wants more than the short run found."""

STATUS_FILTER_ALL: str = "all"
STATUS_FILTER_SEEDING: str = "seeding"
STATUS_DISCONNECTED: str = "disconnected"
TRACKER_WORKING: int = 2
NO_TRACKER_PREFIX: str = "** ["
RECENT_SECONDS: int = 30 * 60
DEFAULT_SPEED_BPS: int = 0
DEFAULT_PROGRESS: float = 0.0
DEFAULT_ETA_SECONDS: int = 0
DEFAULT_HASH: str = ""
DEFAULT_STATE: str = ""
DEFAULT_SAVE_PATH: str = ""

VPN_INTERFACE_PREFERENCE_KEY: str = "current_interface_name"
NO_INTERFACES_CONFIGURED: str = "<none configured>"

SEARCH_COMPLETION_STATUS: str = "Stopped"
# qBittorrent's search status carries the running result count under this key.
SEARCH_STATUS_TOTAL_KEY: str = "total"
POLL_INTERVAL_SECONDS: float = 1.0
EMPTY_SEEDER_COUNT: int = 0
DEFAULT_SEARCH_ID: int = 0
SEARCH_ALL: str = "all"
"""qBittorrent's word for every plugin and for every category."""
QB_MAX_CONCURRENT_SEARCHES: int = 5
"""qBittorrent answers 409 to a search started while this many are running."""
PLUGIN_ENABLED_KEY: str = "enabled"
PLUGIN_CATEGORIES_KEY: str = "supportedCategories"
PLUGIN_CATEGORY_ID_KEY: str = "id"
PLUGIN_NAME_KEY: str = "name"

PluginGroup = tuple[list[str], str]
RES_4K_KEYS: set[str] = {"4k", "2160p"}
RES_1080_KEYS: set[str] = {"1080p"}
RES_720_KEYS: set[str] = {"720p"}

RES_GROUP_4K: str = "4K"
RES_GROUP_1080: str = "1080p"
RES_GROUP_720: str = "720p"
# Catch-all for releases with no parseable or unrecognised resolution (common
# for older/SD TV, e.g. HDTV/DVDRip rips) so they are never silently dropped.
RES_GROUP_OTHER: str = "Other"
# Buckets an automatic pick may draw from, highest first. A pick falls
# through to the next lower bucket when the requested one is empty and never
# reaches ``Other``.
PICK_RESOLUTION_ORDER: tuple[str, ...] = PICK_RESOLUTIONS
_ANY_SEEDERS: int = 1
"""The least that a pick of few sharers accepts."""
# PTN quality values for theatrical captures and pre-release screeners. An
# automatic pick never takes one; manual search still lists them.
PRE_RELEASE_QUALITIES: frozenset[str] = frozenset({"Cam", "Telesync", "Telecine", "Screener"})
_PRE_RELEASE_MISSED_BY_PTN = re.compile(
    r"\b(?:dcp[ ._-]?rip|(?:hq[ ._-]?cam|pre[ ._-]?dvd|pdvd|hd[ ._-]?t[sc])(?:[ ._-]?rip)?"
    r"|work[ ._-]?print|theat(?:er|re)[ ._-]?rip|hq[ ._-]?s[ ._-]?print"
    r"|ts[ ._-]?rip|web[ ._-]?scr(?:eener)?)\b",
    re.IGNORECASE,
)

EXCLUDED_FILES_ENABLED_KEY: str = "excluded_file_names_enabled"
EXCLUDED_FILES_KEY: str = "excluded_file_names"
PROGRAM_PATTERNS: tuple[str, ...] = tuple(
    f"*.{extension}"
    for extension in (
        *("exe", "scr", "pif", "bat", "cmd", "msi", "msix", "appx", "lnk", "url"),
        *("ps1", "vbs", "vbe", "js", "jse", "wsf", "hta", "jar", "reg", "cpl", "dll"),
    )
)
"""What Windows runs on a double click. qBittorrent ignores the case, and looks at the
names of folders too: ``*.com`` would leave out a video in ``Movie.site.com``. ``*.scr`` does
so for a screener in a folder that ends in ``.SCR``, which no automatic pick takes."""

MAGNET_URL_PREFIX: str = "magnet:?"
TORRENT_FILE_SUFFIX: str = ".torrent"
HTTP_URL_PREFIX: str = "http"

SEARCH_CATEGORY_MOVIES: str = "movies"
SEARCH_CATEGORY_TV: str = "tv"
SEARCH_CATEGORY_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: SEARCH_CATEGORY_MOVIES,
    MediaType.SHOW: SEARCH_CATEGORY_TV,
}

# Releases carry the scene tag (S02, S02E05); "Season 2" in a pattern misses
# most of them. A scoped search runs the tagged pattern and the bare title,
# unions the two, and lets filter_by_scope pick.
SEASON_TAG_TEMPLATE: str = "S{season:02d}"
SEASON_WORD_TEMPLATE: str = "Season {season}"
EPISODE_TAG_TEMPLATE: str = "S{season:02d}E{episode:02d}"
ABSOLUTE_TAG_TEMPLATE: str = "{absolute:02d}"
# A movie query is "Title YYYY"; when that yields nothing the title alone is
# searched and results are kept only when their parsed year matches.
_TRAILING_YEAR = re.compile(r"^(?P<title>.+?)\s+(?P<year>(19|20)\d{2})$")
_RESULT_URL_KEY = "fileUrl"


def get_torrent_client() -> qbittorrentapi.Client | None:
    """Instantiates and verifies the qBittorrent client connection."""
    client: qbittorrentapi.Client = qbittorrentapi.Client(
        host=f"{config.qb_host}:{config.qb_port}",
        EXTRA_HEADERS={"Authorization": f"Bearer {config.qb_api_key}"},
    )

    try:
        client.app_web_api_version()
    except Forbidden403Error as error:
        credentials.mark_invalid(
            CREDENTIAL_QB_API_KEY, f"qBittorrent refused the WebUI key: {error}"
        )
        app_logger.error(f"qBittorrent refused the WebUI API key: {error}")
        return None
    except APIConnectionError as error:
        credentials.mark_unreachable(CREDENTIAL_QB_API_KEY, str(error))
        app_logger.error(f"Failed to connect to qBittorrent Web UI: {error}")
        return None
    credentials.mark_ok(CREDENTIAL_QB_API_KEY)
    return client


def is_connected(client: qbittorrentapi.Client, transfers: list[TransferInfo]) -> bool:
    """Whether qBittorrent reaches others at all: data came lately, or a tracker
    answered its last question. Its own status and the nodes it knows can stay as
    they were for long after the network is gone."""
    info: Any = client.transfer_info()
    if info["connection_status"] == STATUS_DISCONNECTED:
        return False
    if any(t.idle_seconds is not None and t.idle_seconds < RECENT_SECONDS for t in transfers):
        return True
    return any(_has_working_tracker(client, transfer.hash) for transfer in transfers)


def _has_working_tracker(client: qbittorrentapi.Client, torrent_hash: str) -> bool:
    try:
        trackers: Any = client.torrents_trackers(torrent_hash)
    except NotFound404Error:  # removed meanwhile
        return False
    return any(
        tracker["status"] == TRACKER_WORKING
        for tracker in trackers
        # DHT and the like are listed too, and always work.
        if not tracker["url"].startswith(NO_TRACKER_PREFIX)
    )


def _idle_seconds(torrent: Any) -> int | None:
    """Since the last data, or since it was added while there was none."""
    since = max(torrent.get("last_activity", 0), torrent.get("added_on", 0))
    return max(int(time.time()) - since, 0) if since > 0 else None


def get_active_transfers(client: qbittorrentapi.Client) -> list[TransferInfo]:
    """Retrieves current torrent transfers from the client."""
    torrents: Any = client.torrents_info(status_filter=STATUS_FILTER_ALL)
    parsed_transfers: list[TransferInfo] = []

    for torrent in torrents:
        transfer_state: TransferInfo = TransferInfo(
            name=torrent.get("name", ""),
            size=torrent.get("size", DEFAULT_SPEED_BPS),
            progress=torrent.get("progress", DEFAULT_PROGRESS),
            hash=torrent.get("hash", DEFAULT_HASH),
            state=torrent.get("state", DEFAULT_STATE),
            download_speed=torrent.get("dlspeed", DEFAULT_SPEED_BPS),
            upload_speed=torrent.get("upspeed", DEFAULT_SPEED_BPS),
            eta_seconds=torrent.get("eta", DEFAULT_ETA_SECONDS),
            save_path=torrent.get("save_path", DEFAULT_SAVE_PATH),
            content_path=torrent.get("content_path", ""),
            seeders=max(torrent.get("num_complete", 0), torrent.get("num_seeds", 0), 0),
            availability=torrent.get("availability"),
            idle_seconds=_idle_seconds(torrent),
        )
        parsed_transfers.append(transfer_state)

    return parsed_transfers


def stop_seeding_transfers(client: qbittorrentapi.Client) -> None:
    """Stops torrent transfers from seeding in the client."""
    torrents: Any = client.torrents_info(status_filter=STATUS_FILTER_SEEDING)

    for torrent in torrents:
        client.torrents_pause(torrent.get("hash", ""))
        app_logger.info(f"Succesfully stopped torrent:{torrent.get('name', '')}")


def has_transfer(client: qbittorrentapi.Client, torrent_hash: str) -> bool:
    """Whether qBittorrent currently holds a torrent with this info-hash."""
    torrents: Any = client.torrents_info(torrent_hashes=torrent_hash.lower())
    return any(t.get("hash", "").lower() == torrent_hash.lower() for t in torrents)


def resume_transfer(client: qbittorrentapi.Client, torrent_hash: str) -> None:
    """Resume one torrent. A no-op on a torrent that is already running."""
    client.torrents_resume(torrent_hashes=torrent_hash.lower())
    app_logger.info(f"Resumed torrent {torrent_hash.lower()}")


def remove_transfer(
    client: qbittorrentapi.Client, torrent_hash: str, *, delete_files: bool = False
) -> None:
    """Remove one torrent from qBittorrent; its files only when asked."""
    client.torrents_delete(torrent_hashes=torrent_hash.lower(), delete_files=delete_files)
    app_logger.info(
        f"Removed torrent {torrent_hash.lower()} (files {'deleted' if delete_files else 'kept'})"
    )


def matches_vpn_allowlist(current_interface: str, allowlist: Sequence[str]) -> bool:
    """
    Case-insensitive membership test for a bound interface against the allowlist.

    An empty allowlist matches nothing: an unconfigured allowlist must never be
    read as "allow any interface".
    """
    if not allowlist:
        return False

    normalized: str = current_interface.strip().lower()
    if not normalized:
        return False

    return normalized in {name.strip().lower() for name in allowlist}


def block_programs(client: qbittorrentapi.Client) -> None:
    """Make qBittorrent leave program files out of every torrent added from now on: a
    video never comes as one. Patterns the user added stay."""
    preferences: dict[str, Any] = client.app_preferences()
    present = str(preferences.get(EXCLUDED_FILES_KEY, "")).splitlines()
    missing = [pattern for pattern in PROGRAM_PATTERNS if pattern not in present]
    if preferences.get(EXCLUDED_FILES_ENABLED_KEY) is True and not missing:
        return
    client.app_set_preferences(
        {
            EXCLUDED_FILES_ENABLED_KEY: True,
            EXCLUDED_FILES_KEY: "\n".join([*filter(str.strip, present), *missing]),
        }
    )
    app_logger.info("qBittorrent now leaves out program files.")


def is_vpn_bound(
    client: qbittorrentapi.Client,
    accepted_interfaces: Sequence[str] | None = None,
) -> bool:
    """
    Verifies that qBittorrent is bound to one of the accepted VPN interfaces.
    This guarantees traffic halts if the VPN drops, bypassing the need for host OS process checks.

    Falls back to the configured allowlist when accepted_interfaces is omitted.
    Passing an empty sequence denies every interface rather than falling back.
    """
    allowlist: tuple[str, ...] = (
        tuple(accepted_interfaces)
        if accepted_interfaces is not None
        else config.vpn_interface_allowlist
    )

    try:
        preferences: dict[str, Any] = client.app_preferences()
        current_interface: str = str(preferences.get(VPN_INTERFACE_PREFERENCE_KEY, ""))

        if matches_vpn_allowlist(current_interface, allowlist):
            app_logger.info(
                f"VPN check passed. qBittorrent is bound to '{current_interface}' "
                f"(accepted: {', '.join(allowlist)})."
            )
            return True

        app_logger.critical(
            f"SECURITY ALERT: qBittorrent is bound to '{current_interface}', but requires "
            f"one of: {', '.join(allowlist) or NO_INTERFACES_CONFIGURED}. Download rejected."
        )
        return False
    except Exception as e:
        app_logger.error(f"Failed to verify network interface binding: {e}")
        return False


def build_search_patterns(
    query: str, scope: TorrentSearchScope, absolute: int | None = None
) -> list[str]:
    """The plugin patterns a scope needs, most specific first.

    Whole-title and whole-series scopes search the bare query. A season scope
    searches ``Title S0N``, ``Title Season N`` (uploaders use either) and the
    bare title (complete-series packs only surface there); an episode scope
    searches ``Title S0NE0M`` and ``Title S0N`` so a season pack remains a
    fallback. With ``absolute``, an episode scope also searches the fansub
    form ``Title NN`` before the season tag.
    """
    if scope.season is None:
        return [query]
    season_tag = f"{query} {SEASON_TAG_TEMPLATE.format(season=scope.season)}"
    season_word = f"{query} {SEASON_WORD_TEMPLATE.format(season=scope.season)}"
    if scope.episode is None:
        return [season_tag, season_word, query]
    episode_tag = (
        f"{query} {EPISODE_TAG_TEMPLATE.format(season=scope.season, episode=scope.episode)}"
    )
    if absolute is None:
        return [episode_tag, season_tag]
    absolute_tag = f"{query} {ABSOLUTE_TAG_TEMPLATE.format(absolute=absolute)}"
    return [episode_tag, absolute_tag, season_tag]


def build_search_pattern(query: str, scope: TorrentSearchScope) -> str:
    """The primary (most specific) pattern for a scope."""
    return build_search_patterns(query, scope)[0]


def split_trailing_year(query: str) -> tuple[str, int] | None:
    """``"Storks 2016"`` -> ``("Storks", 2016)``; ``None`` when no year trails."""
    match = _TRAILING_YEAR.match(query.strip())
    if match is None:
        return None
    return match.group("title"), int(match.group("year"))


def filter_by_year(results: list[dict[str, Any]], year: int) -> list[dict[str, Any]]:
    """Keeps releases whose parsed year is ``year``. Releases with no parseable
    year are dropped: without the year in the pattern they are the noise."""
    kept: list[dict[str, Any]] = []
    for result in results:
        parsed_year = parse_release_name(result.get("fileName", "")).get("year")
        if parsed_year == year:
            kept.append(result)
    return kept


def union_by_url(batches: Sequence[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for batch in batches:
        for result in batch:
            url = result.get(_RESULT_URL_KEY, "")
            if url in seen:
                continue
            seen.add(url)
            merged.append(result)
    return merged


def _parsed_seasons(parsed_season: Any) -> list[int]:
    """Normalises PTN's season field (int, list, or None) to a list of ints."""
    if parsed_season is None:
        return []
    if isinstance(parsed_season, list):
        return [int(s) for s in parsed_season]
    return [int(parsed_season)]


def filter_by_scope(
    results: list[dict[str, Any]], scope: TorrentSearchScope
) -> list[dict[str, Any]]:
    """Drops results that do not match the requested season/episode.

    Movie and whole-series scopes are returned unchanged. For a season or episode
    scope, each result's filename is PTN-parsed and classified:

    - primary: the release targets exactly the requested season (a single-season
      pack, or the exact requested episode within it).
    - fallback: a multi-season range pack that spans the requested season, or a
      complete-series pack (no parseable season). Kept so the set is never empty.

    Primary matches are returned before fallbacks; everything else is dropped.
    """
    if scope.season is None:
        return results

    primary: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []

    for result in results:
        parsed: dict[str, Any] = _parse_episode_name(result.get("fileName", ""))
        seasons: list[int] = _parsed_seasons(parsed.get("season"))
        episode: Any = parsed.get("episode")

        if not seasons:
            fallback.append(result)
            continue

        if len(seasons) > 1:
            if scope.season in seasons:
                fallback.append(result)
            continue

        if seasons[0] != scope.season:
            continue

        if scope.episode is None or episode == scope.episode:
            primary.append(result)
        elif episode is None:
            fallback.append(result)

    return primary + fallback


def execute_plugin_search(
    client: qbittorrentapi.Client,
    query: str,
    category: str,
    timeout_seconds: int | None = None,
    groups: list[PluginGroup] | None = None,
) -> list[dict[str, Any]]:
    """Runs the qBittorrent plugin search loop and returns raw results.

    Polls until all plugins report completion or the timeout is reached (the
    configured one unless ``timeout_seconds`` is given), at which point any
    still-running plugins are forcibly stopped before results are fetched.
    """
    timeout: int = config.search_timeout_seconds if timeout_seconds is None else timeout_seconds
    search_progress.start(query, category)
    try:
        if groups is None:
            groups = plugin_groups(list(client.search_plugins()), category)
        return _run_plugin_search(client, query, category, timeout, groups)
    finally:
        search_progress.finish(query, category)


def plugin_groups(plugins: Sequence[dict[str, Any]], category: str) -> list[PluginGroup]:
    """Which enabled plugins search ``category`` and which search ``all``.

    qBittorrent silently skips a plugin that does not list the requested
    category, so those plugins search every category instead and the scope
    filters downstream keep only matching releases. An empty plugin list
    falls back to qBittorrent's own ``all`` plugins selector."""
    supporting: list[str] = []
    others: list[str] = []
    for item in plugins:
        if not item.get(PLUGIN_ENABLED_KEY):
            continue
        categories = {
            c.get(PLUGIN_CATEGORY_ID_KEY) if isinstance(c, dict) else c
            for c in item.get(PLUGIN_CATEGORIES_KEY, [])
        }
        (supporting if category in categories else others).append(str(item[PLUGIN_NAME_KEY]))
    if not supporting and not others:
        return [([SEARCH_ALL], category)]
    if category == SEARCH_ALL:
        return [(supporting + others, SEARCH_ALL)]
    groups: list[PluginGroup] = []
    if supporting:
        groups.append((supporting, category))
    if others:
        groups.append((others, SEARCH_ALL))
    return groups


class SearchSlots:
    """Process-wide budget of running qBittorrent search jobs, shared by every
    caller (web, bot, follow poll), so concurrent requests stay under the 409 cap.
    A claim takes all its slots at once, so two callers each holding part of
    what they need can never wait on each other."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._free = capacity
        self._changed = threading.Condition()

    @contextmanager
    def claim(self, count: int) -> Iterator[None]:
        wanted = min(count, self._capacity)
        with self._changed:
            self._changed.wait_for(lambda: self._free >= wanted)
            self._free -= wanted
        try:
            yield
        finally:
            with self._changed:
                self._free += wanted
                self._changed.notify_all()


search_slots = SearchSlots(QB_MAX_CONCURRENT_SEARCHES)


def _quietly(action: str, search_id: int, call: Any) -> None:
    """Cleanup must not mask the search outcome or skip the remaining jobs."""
    try:
        call(search_id=search_id)
    except Exception as exc:
        app_logger.warning(f"Search {action} for job {search_id} failed: {exc}")


def _run_plugin_search(
    client: qbittorrentapi.Client,
    query: str,
    category: str,
    timeout: int,
    groups: list[PluginGroup],
) -> list[dict[str, Any]]:
    search_ids: list[int] = []
    with search_slots.claim(len(groups)):
        try:
            return _poll_groups(client, query, category, timeout, groups, search_ids)
        finally:
            for search_id in search_ids:
                _quietly("delete", search_id, client.search_delete)


def _poll_groups(
    client: qbittorrentapi.Client,
    query: str,
    category: str,
    timeout: int,
    groups: list[PluginGroup],
    search_ids: list[int],
) -> list[dict[str, Any]]:
    """Start one job per group, poll them to completion or timeout, collect
    results. ``search_ids`` is filled as jobs start so the caller deletes every
    job that started, even when a later start fails."""
    for names, group_category in groups:
        job: dict[str, Any] = client.search_start(
            pattern=query, plugins=names, category=group_category
        )
        search_ids.append(int(job.get("id", DEFAULT_SEARCH_ID)))
    running: set[int] = set(search_ids)
    totals: dict[int, int] = {}
    start_time: float = time.time()

    while running:
        if time.time() - start_time >= timeout:
            app_logger.info(f"Search timeout reached ({timeout}s). Terminating hanging plugins.")
            for search_id in running:
                _quietly("stop", search_id, client.search_stop)
            break

        for search_id in list(running):
            status: list[dict[str, Any]] = client.search_status(search_id=search_id)
            if not status:
                continue
            totals[search_id] = int(status[0].get(SEARCH_STATUS_TOTAL_KEY, 0))
            if status[0].get("status") == SEARCH_COMPLETION_STATUS:
                running.discard(search_id)
        search_progress.update(query, category, results=sum(totals.values()))
        if running:
            time.sleep(POLL_INTERVAL_SECONDS)

    found: list[dict[str, Any]] = []
    for search_id in search_ids:
        results: Any = client.search_results(search_id=search_id, limit=0)
        found.extend(results.get("results", []))
    search_progress.update(query, category, results=len(found))
    return found


def pattern_workers(*, pending: int, groups: int, concurrency: int) -> int:
    """Patterns searched at once. Each pattern runs one qBittorrent job per
    plugin group, and the jobs in flight must stay within qBittorrent's cap."""
    return max(1, min(concurrency, pending, QB_MAX_CONCURRENT_SEARCHES // max(1, groups)))


def _pattern_cache_key(pattern: str, category: str) -> str:
    """Raw plugin results are cached per pattern and category, so every query
    that shares a pattern (a season scope and its bare title, a TMDB title and
    a typed one) reuses one plugin run."""
    return f"torrent_search_{category}_{pattern.casefold()}"


def run_pattern_searches(
    client: qbittorrentapi.Client, patterns: Sequence[str], category: str
) -> dict[str, list[dict[str, Any]]]:
    """Raw results per pattern. Cached patterns are served from the cache; the
    rest run concurrently, so wall time is one search timeout, not one per
    pattern. qBittorrent runs several search jobs at once."""
    results: dict[str, list[dict[str, Any]]] = {}
    pending: list[str] = []
    # Read once here, in the request thread; the pool threads do not see the context.
    timeout_override: int | None = search_timeout_override.get()
    for pattern in dict.fromkeys(patterns):
        cached: Any = (
            None
            if timeout_override is not None
            else app_cache.get(_pattern_cache_key(pattern, category))
        )
        if cached is not None:
            app_logger.info(f"Returning cached results for pattern: '{pattern}'")
            results[pattern] = cached
        else:
            pending.append(pattern)
    if not pending:
        return results
    groups = plugin_groups(list(client.search_plugins()), category)

    def run(pattern: str) -> list[dict[str, Any]]:
        app_logger.info(f"Initiating new search for pattern: '{pattern}' category: '{category}'")
        found = execute_plugin_search(client, pattern, category, timeout_override, groups)
        app_logger.info(f"Search for '{pattern}' found {len(found)} results.")
        app_cache.set(
            _pattern_cache_key(pattern, category), found, expire=config.cache_expiration_seconds
        )
        return found

    workers = pattern_workers(
        pending=len(pending), groups=len(groups), concurrency=config.search_concurrency
    )
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pattern, found in zip(pending, pool.map(run, pending), strict=True):
            results[pattern] = found
    return results


def search_queries(query: str, alt_query: str | None) -> list[str]:
    """The primary query and, when it differs, the alternate spelling."""
    queries: list[str] = [query]
    if alt_query and alt_query.strip().casefold() != query.strip().casefold():
        queries.append(alt_query.strip())
    return queries


def request_patterns(
    queries: Sequence[str], scope: TorrentSearchScope, absolute: int | None = None
) -> list[str]:
    """Every plugin pattern one search request runs: each query's scope
    patterns and, for a movie with a trailing year, the bare title's too.
    The prefetch runs exactly these; the progress endpoint reports on them."""
    patterns: list[str] = []
    for q in queries:
        patterns.extend(build_search_patterns(q, scope, absolute))
        if scope.media_type is MediaType.MOVIE and (split := split_trailing_year(q)):
            patterns.extend(build_search_patterns(split[0], scope))
    return list(dict.fromkeys(patterns))


def search_progress_for(
    query: str, alt_query: str | None, scope: TorrentSearchScope, absolute: int | None = None
) -> TorrentSearchProgress:
    """Where the search for these parameters stands, from the registry and
    the pattern cache; never touches qBittorrent."""
    category: str = SEARCH_CATEGORY_BY_MEDIA_TYPE[scope.media_type]
    patterns = request_patterns(search_queries(query, alt_query), scope, absolute)
    return search_progress.aggregate(
        patterns,
        category,
        timeout_seconds=config.search_timeout_seconds,
        cached_results=lambda p: app_cache.get(_pattern_cache_key(p, category)),
    )


def search_torrents(
    client: qbittorrentapi.Client,
    query: str,
    scope: TorrentSearchScope,
    absolute: int | None = None,
) -> list[dict[str, Any]]:
    """Union of the raw results for every pattern the scope needs."""
    category: str = SEARCH_CATEGORY_BY_MEDIA_TYPE[scope.media_type]
    patterns = build_search_patterns(query, scope, absolute)
    by_pattern = run_pattern_searches(client, patterns, category)
    parsed_results: list[dict[str, Any]] = union_by_url([by_pattern[p] for p in patterns])
    app_logger.info(f"Search for '{query}' completed. {len(parsed_results)} total results.")
    return parsed_results


def is_addable_source(file_url: str) -> bool:
    """True if the URL is a usable torrent source.

    A magnet URI or an http ``.torrent`` file URL add to qBittorrent directly;
    an http HTML details page has its magnet scraped at download time. All three
    are torrent sources the plugins return, so any magnet or http URL qualifies.
    """
    return file_url.startswith(MAGNET_URL_PREFIX) or file_url.startswith(HTTP_URL_PREFIX)


def filter_and_sort_results(
    results: list[dict[str, Any]], minimum_seeders: int | None = None
) -> list[dict[str, Any]]:
    """Filters by minimum seeders, the configured ones unless given, keeps addable
    sources, sorts by seeders descending."""
    floor: int = config.minimum_seeders if minimum_seeders is None else minimum_seeders
    filtered: list[dict[str, Any]] = []

    for res in results:
        file_url: str = res.get("fileUrl", "")
        seed_count: int = res.get("nbSeeders", EMPTY_SEEDER_COUNT)

        has_enough_seeds: bool = seed_count >= floor

        if has_enough_seeds and is_addable_source(file_url):
            filtered.append(res)

    filtered.sort(key=lambda x: x.get("nbSeeders", EMPTY_SEEDER_COUNT), reverse=True)
    return filtered


def group_by_resolution(
    results: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Categorizes parsed torrent dictionaries by target resolutions.

    Results with no parseable or unrecognised resolution fall into an ``Other``
    bucket rather than being dropped, so valid low-tag releases still reach the
    caller.
    """
    grouped: dict[str, list[dict[str, Any]]] = {
        RES_GROUP_4K: [],
        RES_GROUP_1080: [],
        RES_GROUP_720: [],
        RES_GROUP_OTHER: [],
    }

    for result in results:
        parsed: dict[str, Any] = parse_release_name(result.get("fileName", ""))
        resolution: str = str(parsed.get("resolution", "")).lower()

        if resolution in RES_4K_KEYS:
            grouped[RES_GROUP_4K].append(result)
        elif resolution in RES_1080_KEYS:
            grouped[RES_GROUP_1080].append(result)
        elif resolution in RES_720_KEYS:
            grouped[RES_GROUP_720].append(result)
        else:
            grouped[RES_GROUP_OTHER].append(result)

    return {k: v for k, v in grouped.items() if v}


def _parse_episode_name(name: str) -> dict[str, Any]:
    """PTN over ``name`` with any release version after the episode code removed."""
    parsed: dict[str, Any] = parse_release_name(strip_release_version(name))
    return parsed


def is_exact_season_pack(name: str, season: int) -> bool:
    """Whether a release name targets exactly one whole season: a single parsed
    season equal to ``season`` and no episode. Single episodes, multi-episode
    releases, multi-season ranges and complete series packs all fail."""
    parsed: dict[str, Any] = _parse_episode_name(name)
    return _parsed_seasons(parsed.get("season")) == [season] and parsed.get("episode") is None


def is_whole_series(name: str, seasons: int) -> bool:
    """Whether a release name targets every season of a show: seasons 1 to
    ``seasons`` and no other, or the complete series without naming any."""
    parsed: dict[str, Any] = _parse_episode_name(name)
    if parsed.get("episode") is not None:
        return False
    named = sorted(_parsed_seasons(parsed.get("season")))
    return named == list(range(1, seasons + 1)) if named else says_complete_series(name)


def is_exact_episode(name: str, season: int, episode: int) -> bool:
    """Whether a release name targets exactly one episode: a single parsed
    season equal to ``season`` and a single parsed episode equal to ``episode``.
    Season packs, multi-season ranges, multi-episode releases and complete
    series packs all fail this test."""
    parsed: dict[str, Any] = _parse_episode_name(name)
    return _parsed_seasons(parsed.get("season")) == [season] and parsed.get("episode") == episode


def is_absolute_episode(name: str, absolute: int) -> bool:
    """Whether a fansub-style name (no parsed season) carries ``absolute``."""
    if _parsed_seasons(_parse_episode_name(name).get("season")):
        return False
    return parse_absolute_episode(name) == absolute


def is_movie_release(name: str) -> bool:
    """Whether a release name carries no parsed season or episode, so it cannot
    be a TV release that happens to share a movie's title."""
    parsed: dict[str, Any] = parse_release_name(name)
    return parsed.get("season") is None and parsed.get("episode") is None


def is_pre_release(name: str) -> bool:
    """Whether a release name parses as a cam, telesync, telecine or screener."""
    parsed: dict[str, Any] = parse_release_name(name)
    return parsed.get("quality") in PRE_RELEASE_QUALITIES or bool(
        _PRE_RELEASE_MISSED_BY_PTN.search(name)
    )


def pick_best(
    grouped: dict[str, list[TorrentResult]],
    *,
    season: int | None,
    episode: int | None,
    resolution: str,
    min_seeders: int,
    fallback: bool = True,
    absolute: int | None = None,
    prefer_multi_audio: bool = False,
    quality: ReleaseQuality = ReleaseQuality.HOME,
    exclude: Iterable[str] = (),
    not_before: date | None = None,
    whole_series_of: int | None = None,
    lower_quality: bool = False,
    any_seeders: bool = False,
) -> TorrentResult | MissReason:
    """The automatic pick rule over grouped search results.

    Pure: no I/O and ``grouped`` is not modified. In order: only releases
    naming exactly this episode (or, with ``episode`` unset, exactly this
    season's pack; with ``season`` unset too, a movie release, or all of the
    ``whole_series_of`` seasons of a show), never a
    pre-release capture (``PRE_RELEASE_QUALITIES``) or, for the ``CAPTURE``
    quality, nothing else; only those not marked as another title and with at
    least ``min_seeders``,
    the ``resolution`` bucket or failing that, with ``fallback``, each lower
    bucket in ``PICK_RESOLUTION_ORDER`` (``Other`` only for a capture, which
    often names no resolution), then the most seeded release,
    ties broken by the larger file. When nothing qualifies, why: the nearest miss.
    With ``absolute``, an episode also matches a fansub name carrying that
    absolute number; ``prefer_multi_audio`` ranks multi audio releases first
    inside a bucket, never past the seeder floor. ``exclude`` holds the
    info-hashes and release names of copies that are never picked. A release
    uploaded before ``not_before`` is another show's; without a date it stays.
    Two things that only somebody can ask for: ``lower_quality`` also takes what is
    in no bucket of the order, after everything that is, and ``any_seeders``
    what lists at least one seeder, when nothing has ``min_seeders``.
    """
    left_out = {text.strip().casefold() for text in exclude if text.strip()}

    def is_left_out(result: TorrentResult) -> bool:
        magnet = MAGNET_HASH_PATTERN.search(result.fileUrl)
        return result.fileName.strip().casefold() in left_out or (
            magnet is not None and magnet[1].casefold() in left_out
        )

    def is_too_old(result: TorrentResult) -> bool:
        uploaded = result.uploaded_on
        return not_before is not None and uploaded is not None and uploaded < not_before

    def targets(name: str) -> bool:
        if whole_series_of is not None:
            return is_whole_series(name, whole_series_of)
        if season is None:
            return is_movie_release(name)
        if episode is None:
            return is_exact_season_pack(name, season)
        if is_exact_episode(name, season, episode):
            return True
        return absolute is not None and is_absolute_episode(name, absolute)

    def rank(result: TorrentResult) -> tuple[bool, int, int]:
        return (prefer_multi_audio and result.multiAudio, result.nbSeeders, result.fileSize)

    start: int = PICK_RESOLUTION_ORDER.index(resolution)
    buckets = PICK_RESOLUTION_ORDER[start:] if fallback else (resolution,)
    wants_capture = quality is ReleaseQuality.CAPTURE
    if (wants_capture and fallback) or lower_quality:
        buckets = (*buckets, RES_GROUP_OTHER)

    def copies(bucket: str) -> list[TorrentResult]:
        return [
            result
            for result in grouped.get(bucket, [])
            if targets(result.fileName)
            and not is_too_old(result)
            and result.titleMatch is not False
            and is_pre_release(result.fileName) is wants_capture
        ]

    for least in (min_seeders, _ANY_SEEDERS) if any_seeders else (min_seeders,):
        for bucket in buckets:
            candidates = [
                result
                for result in copies(bucket)
                if result.nbSeeders >= least and not is_left_out(result)
            ]
            if candidates:
                return max(candidates, key=rank)
    accepted = [result for bucket in buckets for result in copies(bucket)]
    every = [result for bucket in grouped for result in copies(bucket)]
    if not all(map(is_left_out, accepted)):
        return MissReason.FEW_SHARERS
    if not all(map(is_left_out, every)):
        return MissReason.OTHER_QUALITY
    return MissReason.FAILED_BEFORE if every else MissReason.NOT_LISTED
