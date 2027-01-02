# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.43.0] - 2027-01-01

### Added

- `GET /search/torrents/pick` takes `lower_quality` (also below 720p or no resolution in the name) and `any_seeders` (at least one, when nothing has the minimum), for when somebody asks for it (MickMarch/medialab#286).

## [1.42.0] - 2027-01-01

### Added

- The answer without a copy of `GET /search/torrents/pick` says why with `reason`: too few sharers, only in another quality, only copies that failed before, or not listed at all. The nearest miss wins (MickMarch/medialab#286).

## [1.41.0] - 2026-12-31

### Added

- `GET /transfers` says how many share each torrent, how much of it is there between them, how long ago data came, and whether qBittorrent is connected (MickMarch/medialab#280).

## [1.40.0] - 2026-12-31

### Added

- Search results, suggestions, Discover lists and title details name the country of a show that shares its name with another (MickMarch/medialab#274).

## [1.39.0] - 2026-12-31

### Added

- `GET /search/tmdb/show/{id}/origin`: the countries and original language of a show, and whether another show has the same name (MickMarch/medialab#274).

## [1.38.0] - 2026-12-31

### Added

- `whole_series_of` on `GET /search/torrents/pick`: one release with every season of a show (MickMarch/medialab#274).

## [1.37.0] - 2026-12-31

### Added

- `tmdb_id` and `aired` on `GET /search/torrents/pick`: a show also goes by its other names on TMDB, a release that names a country the show is not from is refused, and so is one uploaded before the episode aired (MickMarch/medialab#274).

### Fixed

- "Love Island US" counts as "Love Island USA" and is searched for too; plain "Love Island" does not (MickMarch/medialab#274).

## [1.36.1] - 2026-12-31

### Fixed

- Program files (`.exe` and the like) are left out of every download: qBittorrent is told so before a torrent is added, and patterns of your own stay, also those saved while the setting was off (MickMarch/medialab#270).
- `DCPRip` releases count as cinema recordings and are not picked as a home release (MickMarch/medialab#270).
- Releases dubbed in Ukrainian (`Ukr Dub`) are recognised by the language filter (MickMarch/medialab#270).

## [1.36.0] - 2026-12-31

### Added

- `exclude` on `GET /search/torrents/pick`: the info-hash or release name of copies that failed before and are not picked again (MickMarch/medialab#263).

## [1.35.0] - 2026-12-25

### Added

- `imdb_id` on `GET /search/tmdb/{media_type}/{tmdb_id}/full`, in the same TMDB call (MickMarch/medialab#252).

## [1.34.0] - 2026-12-25

### Added

- `is_cancelled` on `GET /discover/movie/{tmdb_id}/availability` (MickMarch/medialab#242).

## [1.33.0] - 2026-12-25

### Added

- `list` on `GET /discover/{media_type}`: Christmas, Halloween, Summer, Winter,
  Valentine's and Kids, and `lists` on the genre list with the ones on offer
  today by the local date, `TZ` (MickMarch/medialab#241).

## [1.32.0] - 2026-12-23

### Added

- `GET /search/tmdb/suggest`: up to seven names for a half-typed title or person, names that begin with the text first, with its own rate limit (MickMarch/medialab#237).

## [1.31.0] - 2026-12-22

### Added

- `GET /discover/movie/{tmdb_id}/availability`: when a movie is in cinemas and out at home, the earliest in any region (MickMarch/medialab#205).
- `GET /search/torrents/pick` takes `quality` (`home`, or `capture` for cinema recordings only), `title` and `year` to refuse releases of another title, and `fallback` to decide about a lower resolution; the answer says its `resolution` (MickMarch/medialab#205, MickMarch/medialab#215).

### Fixed

- More names of cinema recordings are recognised: `TSRip`, `HDTSRip`, `WEB.SCR`.

## [1.30.0] - 2026-12-22

### Added

- `GET /search/torrents` takes `title` and `year` and marks each result with `titleMatch`, so a client can put releases of the picked title first (MickMarch/medialab#197).

## [1.29.0] - 2026-12-21

### Added

- Person credits carry `guest`: a TV acting credit of at most two episodes with
  no other part on the show (MickMarch/medialab#195). Cached person entries
  from before are not reused.

## [1.28.0] - 2026-12-21

### Added

- Title and person pages (MickMarch/medialab#191). `GET /search/tmdb/{media_type}/{tmdb_id}/full`
  returns a `TitleDetail` with key crew, cast and crew from one TMDB call;
  `GET /search/tmdb/person/{person_id}` returns a `PersonDetail` with every
  movie and show credit merged per title (talk and news appearances dropped);
  `GET /search/tmdb/people?query=&page=` searches people by name. Titles and
  people are cached for `PEOPLE_CACHE_SECONDS` (default seven days).
- `404 TMDB_NOT_FOUND` when TMDB has no such title or person.

## [1.27.2] - 2026-12-18

### Fixed

- Searches no longer skip plugins that lack the requested category. qBittorrent
  drops a plugin that does not list `tv` (or `movies`), so four of seven plugins
  never ran for shows; they now search `all` in a second job and the scope
  filters keep the matching releases (MickMarch/medialab#182). Patterns searched
  at once are capped so the jobs in flight stay within qBittorrent's limit of
  five, and finished search jobs are deleted instead of piling up.

## [1.27.1] - 2026-11-20

### Fixed

- Season and episode scope checks read an episode code with a release
  version (`S03E01v2`) instead of treating it as a seasonless release
  (MickMarch/medialab#167).

## [1.27.0] - 2026-11-05

### Added

- `GET /search/tmdb/show/{id}/episode-groups` and
  `GET /search/tmdb/show/{id}/numbering`: a show's TMDB episode groups and
  its map from TMDB numbering to release-season and absolute numbers, with
  auto selection (MickMarch/medialab#162).
- `GET /search/torrents/pick` takes `absolute`: an episode pick also searches
  `Title NN` and accepts fansub names such as `Title - 48 (1080p)`, read by
  a dedicated parser because PTN takes digits from the trailing CRC.
- `GET /search/torrents/pick` takes `prefer_multi_audio`, ranking dual or
  multi audio releases first inside a resolution bucket.

### Changed

- medialab-contracts pinned to v1.7.0.

## [1.26.0] - 2026-11-03

### Added

- `pick_resolution_fallback` runtime setting (`PICK_RESOLUTION_FALLBACK`):
  `lower` (default) keeps today's pick, `none` stops `/search/torrents/pick`
  from taking a lower resolution than requested (MickMarch/medialab#153).

### Changed

- The pick resolutions come from `medialab-contracts` `PICK_RESOLUTIONS`.

## [1.25.0] - 2026-10-31

### Added

- `released=true` on `GET /discover/{media_type}`: only titles out at home.
  Movies come from the most popular with a digital or physical release dated
  by today; shows stay on trending minus those not yet aired, since TV
  popularity alone is led by decades-old procedurals (MickMarch/medialab#142).
- `GET /discover/{media_type}/recommendations/{tmdb_id}` with `released` and
  `limit`: TMDB recommendations for a title, release-checked per movie with
  cached `release_dates` lookups (MickMarch/medialab#142).

## [1.24.1] - 2026-10-30

### Fixed

- The automatic pick (`GET /search/torrents/pick`) never chooses a cam,
  telesync, telecine or screener release, which could sit in a resolution
  bucket (`HDCAM 1080p`) and outrank retail releases on seeders. Applies to
  movie picks and show follows; manual search is unchanged
  (MickMarch/medialab#142).

## [1.24.0] - 2026-10-30

### Added

- `GET /search/torrents/pick` accepts `media_type=movie` (no season or
  episode) and picks a movie release, skipping any release that parses as a
  TV season or episode. `media_type` defaults to `show`, so existing callers
  are unchanged (MickMarch/medialab#142).

### Security

- Bump `certifi` to 2026.10.23 for PYSEC-2026-4320.

## [1.23.0] - 2026-10-07

### Added

- Credential health: `GET /api/v1/health` reports a `credentials` map for the
  TMDB key and the qBittorrent WebUI key. A refusal on any live call marks the
  key invalid at once; a slow probe (`CREDENTIAL_CHECK_INTERVAL_SECONDS`, also
  the runtime setting `credential_check_interval_seconds`) covers keys that
  expire while idle (MickMarch/medialab#136).

## [1.22.0] - 2026-10-05

### Added

- `GET /search/torrents/progress`: where the search for the same parameters
  stands (patterns done out of total, results so far, elapsed and timeout),
  read from an in-process registry the plugin search poll feeds and from the
  pattern cache. Never calls qBittorrent.

### Changed

- medialab-contracts pinned to the tag that carries `TorrentSearchProgress`.

## [1.21.1] - 2026-10-04

### Fixed

- `POST /download` with an HTML details page that cannot be fetched (DNS
  failure, timeout, non-200) now returns `503 SOURCE_UNREACHABLE` with a detail
  saying the request can be retried. A page that was fetched but carries no
  magnet stays `422 INVALID_INPUT`. Previously every scrape failure was 422.
- TMDB search and detail lookups raise `503 TMDB_UNAVAILABLE` when TMDB cannot
  be reached, instead of silently answering with no results. Every TMDB call
  now carries a timeout.

## [1.21.0] - 2026-10-03

### Changed

- `MEDIA_HOST_PATH` is now `MEDIA_MOUNT_PATH`: the in-container path of the
  media root, shared with qBittorrent and the orchestrator through one bind
  mount. Save paths are joined with `/`
  (`MEDIA_MOUNT_PATH/_incoming/<Movies|Shows>`) instead of backslashes,
  which Linux qBittorrent read as a single filename. The service refuses to
  start while a `.env` still sets `MEDIA_HOST_PATH`; rename the key
  (MickMarch/medialab#112).
- `VPN_INTERFACES` defaults to `tun0`, the WireGuard interface inside a
  gluetun network namespace, instead of `NordLynx`. Host installs set the
  adapter name explicitly (MickMarch/medialab#112).
- `.env.example` describes the shared-namespace layout: qBittorrent on
  `127.0.0.1`, `API_PORT=8001` because gluetun's control server owns 8000.

## [1.20.0] - 2026-10-02

### Added

- `GET /search/torrents/pick` picks a single-season pack when `episode` is
  omitted, and takes an optional `timeout_seconds` that makes that one
  search wait longer and skip the result cache
  (MickMarch/medialab#104).

## [1.19.0] - 2026-09-27

### Added

- `GET /search/torrents/pick?query=&season=&episode=&resolution=[&min_seeders=&alt_query=]`
  runs the show search for one episode and returns the single `TorrentResult`
  the pick rule chooses, or `404 NO_CANDIDATE`. The rule (`pick_best`, a pure
  function over the grouped results) keeps only releases naming exactly that
  episode (no season or complete-series packs), drops those below
  `min_seeders` (default: the configured `minimum_seeders`), takes the
  requested resolution bucket or failing that the next lower one (`4K` ->
  `1080p` -> `720p`, never `Other`), then the most seeded release, ties broken
  by the larger file. `resolution` outside those buckets is `422 INVALID_INPUT`.

### Changed

- `medialab-contracts` pin bumped to v1.0.0.

## [1.18.0] - 2026-09-27

### Added

- `GET /search/tmdb/{media_type}/{tmdb_id}/videos?season=` returns a title's
  YouTube trailers and teasers as a contracts `VideosResponse`, official
  first, then trailers before teasers, then newest first. `season` narrows a
  show to one season and is rejected for a movie with `422 INVALID_INPUT`.
  English videos are included alongside the target language. Cached for
  `discover_cache_seconds`; `DELETE /cache` clears it.

### Changed

- `medialab-contracts` pin bumped to v0.12.0.

## [1.17.0] - 2026-09-27

### Added

- `GET /search/tmdb/show/{tmdb_id}/episodes` returns every season and
  episode of a show (specials excluded) as a contracts
  `SeriesEpisodesResponse`, with the next episode to air and the show status.
  Shows with at most 20 seasons fetch every season in one appended TMDB call;
  larger shows fetch one season per call. Cached for `discover_cache_seconds`;
  `DELETE /cache` clears it.

### Changed

- `medialab-contracts` pin bumped to v0.11.0.

## [1.16.0] - 2026-09-27

### Added

- `GET /discover/{media_type}?genre=&page=` returns one TMDB page as a
  contracts `DiscoverResponse`: trending this week without `genre`, the most
  popular titles in `genre` (with a minimum vote count) with it. TMDB `tv` is
  mapped to `show`.
- `GET /discover/{media_type}/genres` returns TMDB's genre list as a
  contracts `GenresResponse`.
- Runtime setting `discover_cache_seconds` (default one day, one hour to
  seven days): how long discover and genre lists stay cached, applied on the
  next cache write. `DELETE /cache` clears them too.

### Changed

- `medialab-contracts` pin bumped to v0.8.0.

## [1.15.0] - 2026-09-26

### Added

- Runtime settings: `GET /settings`, `PUT /settings/{key}`,
  `DELETE /settings/{key}` for the search-behaviour tunables. Overrides
  persist in `SETTINGS_PATH` on the cache volume and apply on the next search.

### Removed

- `core/settings_manager.py` (unused; writing `.env` inside a container
  changes nothing until the container is recreated).

## [1.14.0] - 2026-09-26

### Changed

- Pattern searches run concurrently (`SEARCH_CONCURRENCY`, default 4) and
  raw results are cached per pattern, so a scoped search with an alternate
  title costs one `SEARCH_TIMEOUT_SECONDS` ceiling instead of four.

## [1.13.0] - 2026-09-26

### Added

- `GET /search/torrents` accepts `alt_query`, a second spelling of the title
  (what the user typed) whose results are unioned with the primary query's.

## [1.12.2] - 2026-09-26

### Changed

- A season search also runs the `Season N` pattern; a movie search always
  runs the bare title beside `Title YYYY` and unions the two (bare hits kept
  only when dated to that year).

## [1.12.1] - 2026-09-26

### Fixed

- A season or episode torrent search runs the scene-tagged pattern (`S06`,
  `S06E05`) and the bare title, then unions the results; the old `Season 6`
  pattern missed most releases. A movie search that finds nothing for
  `Title YYYY` retries the bare title and keeps releases dated to that year.

## [1.12.0] - 2026-09-26

### Changed

- Downloads are saved under `MEDIA_HOST_PATH\_incoming\<Movies|Shows>`
  (contracts `STAGING_SUBDIR`) instead of directly in the library folders,
  so Jellyfin never indexes a raw release. The orchestrator places them.

## [1.11.0] - 2026-09-26

### Added

- `DELETE /api/v1/transfers/{hash}?delete_files=true` also deletes the
  torrent's data (default `false`, files kept as before).

## [1.10.0] - 2026-09-25

### Added

- Torrent results carry `languages` (audio languages parsed from the name)
  and `multiAudio`. `AUDIO_LANGUAGE_FILTER` (`lenient` default, `strict`,
  `off`) drops releases tagged with a language other than `TARGET_LANGUAGE`;
  untagged and multi-audio releases stay under `lenient`.

## [1.9.0] - 2026-09-25

### Added

- `GET /transfers` entries carry qBittorrent's `content_path` (contracts
  v0.5.0), the real on-disk root the orchestrator renames from.

## [1.8.0] - 2026-09-25

### Added

- `POST /api/v1/transfers/{hash}/resume` and `DELETE /api/v1/transfers/{hash}`
  (removes the torrent from qBittorrent, files kept). Both 404 with
  `TRANSFER_NOT_FOUND` for an unknown hash. Used by the orchestrator's
  stuck-download remediation.

## [1.7.0] - 2026-09-21

### Changed

- Imports `API_PREFIX`, `API_KEY_HEADER`, `HEALTH_PATH` and `MEDIA_TYPE_SUBDIRS`
  from medialab-contracts v0.4.0 instead of declaring them locally. Wire values
  unchanged.

### Changed

- CI calls the workspace's shared reusable workflow (`MickMarch/medialab`
  `python-ci.yml`) instead of carrying its own copy of the quality gate.
- Releases publish automatically from the CHANGELOG section matching the
  pushed tag (shared `release.yml`).
- Dependabot updates arrive grouped, one PR per ecosystem.

### Fixed

- `.env.example` now lists `API_KEY` (the callee-side inter-service key) and
  documents the `Shows` subdir (was `TV`); `API_HOST` default matches the code.

## [1.6.0] - 2026-09-01

### Added

- `VPN_INTERFACES` config: a comma-separated allowlist of network interface
  names qBittorrent may be bound to, so any VPN provider can be used instead of
  only NordLynx. Defaults to `NordLynx`, so existing deployments need no `.env`
  change. The check stays fail-closed: an empty or unset allowlist rejects every
  download rather than allowing any interface.
- Unit tests for `is_vpn_bound`, which previously had no direct coverage (every
  existing test stubbed it at the router boundary).

### Changed

- The VPN binding check now logs the interface actually in use on every check
  (INFO on match, CRITICAL on mismatch).
- The `VPN_NOT_BOUND` 403 detail now names the accepted interfaces. The bound
  interface is deliberately kept out of the response and logged instead, since
  on VPN drop it is often the host's real LAN adapter name.

## [1.5.0] - 2026-07-20

### Added

- HTML details-page sources are now downloadable. When `source_url` is a tracker
  details page (not a magnet or `.torrent` file), `POST /download` fetches the
  page and scrapes the embedded `magnet:?xt=urn:btih:...`, then adds that magnet
  (`services/source.py`). This is where the seeded results for many shows live
  (e.g. limetorrents), so shows that returned only page URLs are now downloadable.
  An unscrapeable page returns 422. `services/source.py` also centralises source
  classification (magnet / `.torrent` file / HTML page).

### Changed

- Torrent search filtering now keeps any magnet or http source URL (magnet,
  `.torrent` file, or HTML details page) - all three are addable now that pages
  are scraped. Only non-http, non-magnet URLs are dropped.

## [1.4.0] - 2026-07-20

### Changed

- `POST /download` now accepts `source_url` (renamed from `magnet_uri`), which
  may be a magnet URI OR an http `.torrent` file URL. qBittorrent adds either
  directly. This recovers results from plugins that return a `.torrent` link
  instead of a magnet (e.g. torlock), which were previously dropped entirely -
  the reason some TV searches returned no downloadable options.
- Torrent search filtering (`filter_and_sort_results`) now keeps results whose
  `fileUrl` is a magnet OR a `.torrent` file URL. HTML details-page URLs are
  still dropped (magnet-from-page scraping is a later tier).

### Added

- `POST /download` response now includes `torrent_hash`, the resolved BTIH
  info-hash. For a magnet it is parsed from the URI; for a `.torrent` URL it is
  read back from qBittorrent by diffing the tracked-torrent set before and after
  the add (deterministic, equals qBittorrent's own hash, matches the completion
  webhook `%I`). `None` if it could not be resolved; the completion webhook
  backfills it.

## [1.3.3] - 2026-07-17

### Fixed

- Torrent results with no parseable or unrecognised resolution (common for
  older/SD TV rips like HDTV and DVDRip) are now bucketed under `Other` in
  `GET /api/v1/search/torrents` instead of being silently dropped. Previously
  `group_by_resolution` kept only 4K/1080p/720p, so a show search that returned
  only untagged releases came back empty even when viable, well-seeded torrents
  existed (e.g. "The Simpsons Season 23").

## [1.3.2] - 2026-07-17

### Fixed

- Season-scope search pattern changed from an `S0N` tag to `Season N`
  ("The Wire Season 2"), matching how season packs are actually named on
  trackers. The `S0N` form mostly matched single-episode releases, so
  season-scoped searches returned few or no pack hits. Episode scope keeps
  the `S0NE0M` tag.

## [1.3.1] - 2026-07-17

### Fixed

- TV detail route renamed from `GET /api/v1/search/tmdb/tv/{series_id}` to
  `GET /api/v1/search/tmdb/show/{series_id}`, matching the documented API
  surface and the shared `MediaType` vocabulary (`movie`/`show`). The
  orchestrator builds this path from `MediaType.SHOW.value`, so the old `tv`
  segment returned 404 through the gateway - which silently disabled the bot's
  TV season/episode scope picker and degraded show title resolution.

## [1.3.0] - 2026-07-02

### Added

- TV season/episode targeting on `GET /api/v1/search/torrents`. `media_type` is
  now a required query param; shows accept optional `season` and `episode`
  params. The search pattern is refined with an `S0N`/`S0NE0M` tag and results
  are strictly filtered to the requested season - non-matching seasons are
  dropped, while multi-season range packs and complete-series packs are kept as
  ranked-below fallbacks so the set is never empty. Fixes older seasons being
  buried by the latest season's higher-seeded packs. Consumes the
  `TorrentSearchScope` model from medialab-contracts v0.3.0.

### Changed

- `medialab-contracts` pin bumped to v0.3.0.
- Torrent search plugin category is now chosen from `media_type` (`movies` vs
  `tv`) instead of always `movies`.
- The torrent search cache key now varies by `media_type`/`season`/`episode`, so
  a season-specific search no longer returns a cached whole-series result set.

## [1.2.1] - 2026-06-29

### Fixed

- Install `git` in the Docker build stage so `uv sync` can clone the
  `medialab-contracts` git-ref dependency (the v1.2 migration made it a git
  dependency, but the Dockerfile lacked git, failing the build with "Git
  executable not found"). Surfaced by the first whole-project
  `docker compose build`.

## [1.2.0] - 2026-06-26

### Added

- `tmdb_id` (required) on `POST /download`, cached against the torrent hash and
  returned by `GET /transfers/{hash}/info`, so the orchestrator can resolve
  canonical TMDB metadata at completion time.
- Ruff lint + format configuration (`pyproject.toml`), enforcing the workspace
  rule set (`E,F,I,UP,B,SIM,PLR2004`) including the magic-value ban (`PLR2004`).
- Mypy static type checking with the pydantic plugin.
- Pre-commit hooks (ruff, whitespace, eof, yaml/toml checks).
- Dependabot config for `uv` and GitHub Actions updates.
- CI now runs lint, format check, mypy, tests, and a dependency audit
  (previously tests only).
- `integration` pytest marker for tests that need real secrets or a live
  service (skipped in CI).

### Changed

- Consume shared models from `medialab-contracts` v0.2.0: `MediaType` (now the
  shared enum, replacing the local `Literal`), `ErrorResponse`, `TransferInfo`,
  and `TransferHashInfo`. `ErrorCode` now sources its shared members from
  `CommonErrorCode`, keeping only the service-specific codes local.
- Bumped `starlette` (>=1.3.1), `pydantic-settings` (>=2.14.2), and `idna`
  (>=3.15) to resolve known CVEs surfaced by the new dependency audit.
  `starlette` 1.3 deprecates using `httpx` with its `TestClient`; migrating
  the test client to `httpx2` is tracked as a follow-up.

### Fixed

- `_resolve_host_path` now raises a clear configuration error when
  `MEDIA_HOST_PATH` is unset, instead of an opaque `AttributeError`.
- Disk-usage error handlers chain the original exception (`raise ... from err`).

## [1.0.2] - 2026-06-05

### Changed

- Standardized system endpoint response schemas: `CacheClearResponse` and `DiskUsageResponse` now include a `status` field matching `HealthResponse`. Removed `message` field from `CacheClearResponse`.

## [1.0.1] - 2026-06-03

### Fixed

- Docker build failure caused by `hatch-vcs` being unable to resolve the package version without git history in the build context. Adds `APP_VERSION` build arg passed as `SETUPTOOLS_SCM_PRETEND_VERSION` at build time.

### Documentation

- Clarified `QB_HOST` in `.env.example`: use `127.0.0.1` for host deployments, `host.docker.internal` for Docker.

## [1.0.0] - 2026-06-02

### Added

- FastAPI REST API wrapping qBittorrent and TMDB
- TMDB multi-search and detail endpoints for movies and TV series
- qBittorrent torrent search via built-in plugin system, results grouped by resolution (4K/1080p/720p)
- Download submission with VPN binding enforcement (NordLynx interface required)
- Transfer listing and stop-seeding control
- Disk usage reporting for mounted save paths
- Application cache with configurable TTL; `DELETE /cache` endpoint for manual eviction
- Static API key authentication via `X-API-Key` header on all endpoints except `/health`
- Per-IP rate limiting: 60 req/min general, 20 req/min on search endpoints; `429` with `Retry-After` header
- Request logging middleware with `X-Request-ID` UUID header for cross-service call correlation
- Structured error responses with typed `ErrorCode` enum across all endpoints
- OpenAPI documentation with auth scheme, error response shapes, and app metadata at `/docs`
- Dockerfile with non-root user and two-stage uv install for minimal image size
- GitHub Actions CI running pytest on push to main and PRs targeting main
- VCS-based versioning via `hatch-vcs` - version derived from git tags
