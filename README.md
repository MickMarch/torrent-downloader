# torrent-downloader

FastAPI microservice wrapping qBittorrent and TMDB for the
[medialab](https://github.com/MickMarch/medialab) suite. It searches metadata
and torrents, submits downloads (VPN-enforced), and reports transfers and disk
usage. It is a downstream worker: only the medialab-orchestrator calls it.

## Prerequisites

### qBittorrent

In the compose stack qBittorrent runs as a container inside the gluetun VPN
namespace, and so does this service: qBittorrent is on `127.0.0.1:8080`, the
tunnel interface is `tun0`, and the workspace provision script seeds the API
key, interface binding and search plugins. Nothing to click. See the
[workspace README](../README.md).

For a host install instead:

1. Install [qBittorrent](https://www.qbittorrent.org/download) (5.2 or newer)
   and launch it.
2. **Tools > Preferences > Web UI**: enable the Web UI, note host and port
   (default `8080`), and generate an API key for `QB_API_KEY`.
3. **Tools > Preferences > Advanced > Network interface**: bind qBittorrent to
   your VPN adapter, then list that adapter name in `VPN_INTERFACES`. Any
   provider works; comma-separate several if you switch. Downloads are rejected
   unless the bound interface matches an entry; an empty list rejects all.
4. Enable the search plugin system and install at least one plugin
   (**View > Search Engine > Search plugins**).
5. If this service runs in a container against host qBittorrent, bind the Web
   UI to `0.0.0.0` and set `QB_HOST=host.docker.internal`. `MEDIA_MOUNT_PATH`
   must then be a path qBittorrent can write, in qBittorrent's own view of the
   filesystem.

### TMDB

Create a free account at [themoviedb.org](https://www.themoviedb.org/),
**Settings > API**, request a v3 key.

## Setup

```bash
uv sync --dev
cp .env.example .env     # then fill in the values
uv run torrent-downloader-dev   # dev, hot-reload
uv run torrent-downloader       # production
```

`.env.example` documents every variable. Interactive docs at `/docs`.

The service runs as a container from the workspace `docker-compose.yml`; see
the [workspace README](../README.md) for the compose flow. `MEDIA_MOUNT_PATH`
is the in-container path of the media root, the same bind mount qBittorrent
and the orchestrator see, so the save paths this service hands to qBittorrent
are plain POSIX paths under it.

## API

All paths under `/api/v1`. Every endpoint except `/health` requires
`X-API-Key: <API_KEY>`; a missing or wrong key returns `403` with
`"code": "UNAUTHORIZED"`.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Public. Uptime, VPN-binding status (bool only) and `credentials`: per-key health (`ok`, `invalid`, `unreachable`, `unknown`) for the TMDB key and the qBittorrent WebUI key. A refusal on any live call marks a key `invalid` at once; a probe every `CREDENTIAL_CHECK_INTERVAL_SECONDS` covers keys that expire while idle. |
| `GET` | `/search/tmdb?query=` | TMDB multi-search (movies + shows). |
| `GET` | `/search/tmdb/movie/{tmdb_id}` | TMDB movie detail. |
| `GET` | `/search/tmdb/show/{tmdb_id}` | TMDB show detail, including the season list. |
| `GET` | `/search/tmdb/show/{tmdb_id}/origin` | The show's countries and original language, and whether another show has the same name apart from a country at its end (`ShowOrigin`). Cached for `DISCOVER_CACHE_SECONDS`. |
| `GET` | `/search/tmdb/show/{tmdb_id}/episode-groups` | The show's TMDB episode groups of type TV (`EpisodeGroupsResponse`) and `auto_group_id`, the one auto numbering resolves to (null is TMDB numbering). Cached for `DISCOVER_CACHE_SECONDS`. |
| `GET` | `/search/tmdb/show/{tmdb_id}/numbering?group=auto` | The show's `ShowNumbering`: each TMDB episode with its release season, release episode and absolute number. `group` is `auto` (the first TV group that holds every aired regular episode once, in at least two release seasons, and differs from TMDB's split), `tmdb` (identity) or a group id (identity when it does not qualify; an id that is not one of the show's TV groups is `422 INVALID_INPUT`). Unaired episodes past the group continue its last release season. |
| `GET` | `/search/tmdb/show/{tmdb_id}/episodes` | Every season and episode of a show (specials excluded) as `SeriesEpisodesResponse`, with the next episode to air and the show status. Cached for `DISCOVER_CACHE_SECONDS`. `503 TMDB_UNAVAILABLE` if TMDB is unconfigured or failing. |
| `GET` | `/search/tmdb/{media_type}/{tmdb_id}/videos?[season=]` | YouTube trailers and teasers of a title (`media_type` is `movie` or `show`) as `VideosResponse`: official first, then trailers before teasers, then newest first. `season` narrows a show to one season; on a movie it is `422 INVALID_INPUT`. English videos are included alongside `TARGET_LANGUAGE`. Cached for `DISCOVER_CACHE_SECONDS`. `503 TMDB_UNAVAILABLE` if TMDB is unconfigured or failing. |
| `GET` | `/search/tmdb/{media_type}/{tmdb_id}/full` | A title with details, key crew, cast (billing order) and crew as `TitleDetail`, from one TMDB call with credits appended. Cached for `PEOPLE_CACHE_SECONDS`. `404 TMDB_NOT_FOUND`, `503 TMDB_UNAVAILABLE`. |
| `GET` | `/search/tmdb/person/{person_id}` | A person and every movie and show credit as `PersonDetail`: cast and crew merged per title, talk and news appearances dropped, unpaged. One TMDB call, cached for `PEOPLE_CACHE_SECONDS`. `404 TMDB_NOT_FOUND`, `503 TMDB_UNAVAILABLE`. |
| `GET` | `/search/tmdb/people?query=&[page=]` | One TMDB page (20) of people matching a name as `PeopleSearchResponse`, each with up to three known-for titles. Cached for `CACHE_EXPIRATION_SECONDS`. `503 TMDB_UNAVAILABLE`. |
| `GET` | `/search/torrents?query=&media_type=[&season=&episode=&alt_query=&title=&year=]` | qBittorrent plugin search grouped by resolution. `media_type` required; shows accept `season`/`episode`, which refine the pattern and filter results to that scope; `alt_query` is a second spelling of the title whose hits are unioned in. Each result carries `languages` and `multiAudio` parsed from its name; With `title` (and `year`), `titleMatch` says whether the name is for that title; nothing is dropped for it. `AUDIO_LANGUAGE_FILTER` drops foreign-tagged releases (see `.env.example`). |
| `GET` | `/search/torrents/progress?query=&media_type=[&season=&episode=&alt_query=]` | Where the search `/search/torrents` would run with the same parameters stands, as `TorrentSearchProgress`: `state` (`idle`, `running`, `done`), patterns done out of total, results so far, elapsed and timeout. Read from an in-process registry and the pattern cache; qBittorrent is not called, so it is cheap to poll once a second. |
| `GET` | `/search/torrents/pick?query=&resolution=[&media_type=&season=&episode=&min_seeders=&alt_query=&timeout_seconds=&absolute=&prefer_multi_audio=&quality=&title=&year=&fallback=&exclude=&whole_series_of=&lower_quality=&any_seeders=]` | The search reduced to the single `TorrentResult` the pick rule chooses. `media_type` defaults to `show`, which needs `season`. `movie` takes no season or episode and keeps only releases with no parsed season or episode. With `episode`: exact-episode releases only (no packs). Without it: exact single-season packs only (no episodes, no multi-season or complete-series packs). Never a cam, telesync, telecine or screener release (manual `/search/torrents` still lists them). Then at least `min_seeders` seeders (default `MINIMUM_SEEDERS`, which is also the least), the requested resolution bucket or, while `PICK_RESOLUTION_FALLBACK` is `lower`, the next lower one (`4K` -> `1080p` -> `720p`, never `Other`; `none` takes only the requested bucket), most seeders then largest file. `timeout_seconds` (bounded like the `search_timeout_seconds` setting) makes this one search wait longer and skip the result cache. With `episode` and `absolute`, the search also runs `Title NN` and a fansub name with no season carrying that absolute number (`Title - 48 (1080p)`) qualifies. `prefer_multi_audio` ranks dual or multi audio releases first inside the bucket, after the seeder floor. `quality=capture` takes only cam, telesync, telecine and screener releases, with `Other` as the last bucket. With `title` (and `year`) a release of another title is refused, and so is a movie release that names no year. `fallback` overrides `PICK_RESOLUTION_FALLBACK` for this pick. `exclude`, which can be repeated, leaves out copies by info-hash or release name. `lower_quality` adds `Other` as the last bucket, and `any_seeders` takes a copy with fewer seeders than the minimum when there is none with enough, but never one with zero; both are only for what somebody asked for by hand. The answer names its `resolution` bucket. `whole_series_of=N` (a show without `season`) takes only a release with all N seasons, or one that says it is the complete series. `404 NO_CANDIDATE` when nothing qualifies, with `reason` for the nearest miss (`few_sharers`, `other_quality`, `failed_before`, `not_listed`); `422 INVALID_INPUT` for a resolution outside those buckets. |
| `GET` | `/discover/{media_type}?[genre=&list=&page=&released=]` | One TMDB page as `DiscoverResponse` (`media_type` is `movie` or `show`): trending this week, with `genre` the most popular titles in it with a minimum vote count, or with `list` one of the lists the genre route names, in season or not. Cached for `DISCOVER_CACHE_SECONDS`. `503 TMDB_UNAVAILABLE` if TMDB is unconfigured or failing. `released=true` keeps only titles out at home: movies switch to `discover/movie` by popularity with `with_release_type=4|5` and `release_date.lte=<today>`; shows stay on trending (or the genre list with `first_air_date.lte`) minus those not yet aired. |
| `GET` | `/discover/{media_type}/recommendations/{tmdb_id}?released=&limit=` | TMDB's first page of recommendations for a title, in its order, as a `DiscoverResponse`. `released=true` keeps only titles out at home: a movie needs a digital or physical release dated by today in any region (`/movie/{id}/release_dates`, cached per movie), a show a first air date by today. `limit` caps the list and stops the release checks once full. Cached like discover. |
| `GET` | `/discover/movie/{tmdb_id}/availability` | `MovieAvailability`: the earliest cinema and home (digital or physical) release date in any region, `null` where TMDB has none, and `is_cancelled`. |
| `GET` | `/discover/{media_type}/genres` | TMDB genre list as `GenresResponse`, cached like discover, with the `lists` on offer today: `trending`, the season's list if there is one, `kids`. Each is a `list` for the route above, which refuses it together with `genre` or `released`. |
| `POST` | `/download` | Body `{source_url, media_type, tmdb_id, dry_run?}`. `source_url` is a magnet, a `.torrent` URL, or an HTML details page. Resolves the save path as `MEDIA_MOUNT_PATH/_incoming/<Movies|Shows>` (staging; the orchestrator places into the library), enforces VPN binding, returns `torrent_hash`. `503 SOURCE_UNREACHABLE` when a details page cannot be fetched (retryable); `422 INVALID_INPUT` when it was fetched but carries no magnet. |
| `GET` | `/transfers` | Active transfers with state. |
| `GET` | `/transfers/{torrent_hash}/info` | Cached `{media_type, host_path, tmdb_id}` for a hash (used by the orchestrator at completion); `host_path` is the contracts field name and carries the save path above. 404 `TRANSFER_NOT_FOUND` if unknown. |
| `POST` | `/transfers/{torrent_hash}/resume` | Resume one torrent; no-op if already running. `404 TRANSFER_NOT_FOUND` if unknown. |
| `DELETE` | `/transfers/{torrent_hash}[?delete_files=true]` | Remove one torrent from qBittorrent, keeping its files unless `delete_files=true`. `404` if unknown. |
| `POST` | `/transfers/stop-seeding` | Pause every completed (seeding) torrent. Never touches in-progress downloads. |
| `GET` | `/storage` | Disk usage of the media path. |
| `GET` | `/settings` | Every runtime setting (search and cache behaviour) with its effective value and source (`default`, `env`, `override`). |
| `PUT` | `/settings/{key}` | Override one setting (`{"value": ...}`); validated against its bounds, persisted to `SETTINGS_PATH`, applied on the next search. |
| `DELETE` | `/settings/{key}` | Drop the override. |
| `DELETE` | `/cache` | Evict all cached data. |

Errors: `{"status": "error", "code": "<ErrorCode>", "detail": "..."}`.
Rate limits per IP: 60/min general, 20/min on `/search/*` and `/discover/*`; `429` carries
`Retry-After`. Every response includes an `X-Request-ID` UUID.

This service is stateless apart from its cache. Completion is signalled by
qBittorrent's run-on-completion hook into the orchestrator, not by polling
this API.

## Development

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy src
```

Standards, workflow and release process: [workspace CLAUDE.md](../CLAUDE.md).
Code-local notes: [CLAUDE.md](CLAUDE.md).
