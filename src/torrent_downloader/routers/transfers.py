"""Transfers router: download submission, transfer listing, and seeding control."""

import qbittorrentapi
from fastapi import APIRouter, Request
from fastapi import status as fastapi_status
from medialab_contracts import MEDIA_TYPE_SUBDIRS, STAGING_SUBDIR, MediaType
from qbittorrentapi.exceptions import Conflict409Error

from torrent_downloader.core.cache import app_cache
from torrent_downloader.core.config import config
from torrent_downloader.core.constants import MAGNET_HASH_PATTERN, TAG_TRANSFERS
from torrent_downloader.core.errors import AppException, ErrorCode
from torrent_downloader.core.limiter import RATE_LIMIT_DEFAULT, limiter
from torrent_downloader.core.logger import app_logger
from torrent_downloader.schemas.downloads import DownloadRequest, DownloadResponse
from torrent_downloader.schemas.errors import ErrorResponse
from torrent_downloader.schemas.transfers import TransferHashInfo, TransferInfoResponse
from torrent_downloader.services.qbittorrent import (
    NO_INTERFACES_CONFIGURED,
    block_programs,
    get_active_transfers,
    get_torrent_client,
    has_transfer,
    is_connected,
    is_vpn_bound,
    remove_transfer,
    resume_transfer,
    stop_seeding_transfers,
)
from torrent_downloader.services.source import (
    ScrapeFailure,
    SourceKind,
    classify_source,
    scrape_magnet_from_page,
)

router = APIRouter(tags=[TAG_TRANSFERS])

MEDIA_TYPE_CACHE_PREFIX = "media_type:"
PATH_SEPARATOR = "/"


_QB_ERROR_RESPONSES = {
    403: {"model": ErrorResponse, "description": "Missing/invalid API key or VPN not bound."},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded."},
    503: {"model": ErrorResponse, "description": "qBittorrent client unavailable."},
}
_DOWNLOAD_ERROR_RESPONSES = {
    **_QB_ERROR_RESPONSES,
    422: {"model": ErrorResponse, "description": "The details page carries no magnet."},
    503: {
        "model": ErrorResponse,
        "description": "qBittorrent client unavailable, or the source page could not be reached.",
    },
}

# (status, code, detail) for each way a details page can fail to yield a magnet.
_SCRAPE_FAILURE_ERRORS: dict[ScrapeFailure, tuple[int, ErrorCode, str]] = {
    ScrapeFailure.UNREACHABLE: (
        fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
        ErrorCode.SOURCE_UNREACHABLE,
        "The source page could not be reached; the request can be retried.",
    ),
    ScrapeFailure.NO_MAGNET: (
        fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
        ErrorCode.INVALID_INPUT,
        "Could not extract a magnet from the details page.",
    ),
}


def _scrape_failure_error(failure: ScrapeFailure) -> AppException:
    status_code, code, detail = _SCRAPE_FAILURE_ERRORS[failure]
    return AppException(status_code=status_code, code=code, detail=detail)


def _extract_hash(magnet_uri: str) -> str | None:
    """Extracts and lowercases the BTIH hash from a magnet URI."""
    match = MAGNET_HASH_PATTERN.search(magnet_uri)
    return match.group(1).lower() if match else None


def _snapshot_hashes(client: qbittorrentapi.Client) -> set[str]:
    """Returns the set of info-hashes qBittorrent currently tracks (lowercased)."""
    return {str(t.get("hash", "")).lower() for t in client.torrents_info(status_filter="all")}


def _resolve_added_hash(client: qbittorrentapi.Client, before: set[str]) -> str | None:
    """Identifies the just-added torrent's hash by diffing against a pre-add snapshot.

    Deterministic under concurrent adds and equal to qBittorrent's own computed
    info-hash (so it matches the completion webhook's ``%I``). Returns ``None``
    when the diff is empty (qB deduped an already-present torrent, or the add
    failed) or ambiguous (more than one new hash), leaving the completion webhook
    to backfill.
    """
    new_hashes = _snapshot_hashes(client) - before
    if len(new_hashes) == 1:
        return next(iter(new_hashes))
    return None


def _resolve_save_path(media_type: MediaType) -> str:
    """Builds the save path handed to qBittorrent: the staging subdir for the
    media type under the shared media mount. qBittorrent, the orchestrator and
    this service all see the mount at the same container path, so the value is
    a plain POSIX path with no host translation."""
    if config.media_mount_path is None:
        raise AppException(
            status_code=fastapi_status.HTTP_500_INTERNAL_SERVER_ERROR,
            code=ErrorCode.INTERNAL_ERROR,
            detail="MEDIA_MOUNT_PATH is not configured.",
        )
    base = config.media_mount_path.rstrip(PATH_SEPARATOR)
    # Downloads land in the staging subdir, beside the Jellyfin library roots,
    # so Jellyfin never indexes a raw release; the orchestrator renames into
    # the library on completion.
    return PATH_SEPARATOR.join((base, STAGING_SUBDIR, MEDIA_TYPE_SUBDIRS[media_type]))


@router.post(
    "/download",
    response_model=DownloadResponse,
    status_code=fastapi_status.HTTP_202_ACCEPTED,
    summary="Submits a selected torrent source (magnet or .torrent URL) to qBittorrent.",
    responses=_DOWNLOAD_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_trigger_download(request: Request, payload: DownloadRequest) -> DownloadResponse:
    """Submit a torrent source (magnet or .torrent URL), enforcing VPN binding beforehand."""
    client: qbittorrentapi.Client | None = get_torrent_client()
    if not client:
        raise AppException(
            status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
            code=ErrorCode.QB_UNAVAILABLE,
            detail="qBittorrent client unavailable.",
        )

    if not is_vpn_bound(client):
        # The bound interface is deliberately omitted: on VPN drop it is often the
        # real LAN adapter name, and this detail reaches the client. It is logged.
        accepted = ", ".join(config.vpn_interface_allowlist) or NO_INTERFACES_CONFIGURED
        raise AppException(
            status_code=fastapi_status.HTTP_403_FORBIDDEN,
            code=ErrorCode.VPN_NOT_BOUND,
            detail=f"qBittorrent is not bound to an accepted VPN interface. Accepted: {accepted}.",
        )

    save_path = _resolve_save_path(payload.media_type)

    if payload.dry_run:
        return DownloadResponse(
            status="success",
            message=f"Dry run bypassed download. Target: {save_path}",
        )

    kind = classify_source(payload.source_url)

    # An HTML details page carries the magnet inside it; scrape it and proceed
    # exactly as for a magnet (the scraped magnet carries the btih hash).
    add_url = payload.source_url
    if kind is SourceKind.HTML_PAGE:
        scraped = scrape_magnet_from_page(payload.source_url)
        if isinstance(scraped, ScrapeFailure):
            raise _scrape_failure_error(scraped)
        add_url = scraped
        kind = SourceKind.MAGNET

    # A magnet's hash is in the URI; a .torrent file's hash is only known after
    # qBittorrent computes it, so snapshot the tracked hashes and diff post-add.
    is_magnet = kind is SourceKind.MAGNET
    pre_add_hashes = set() if is_magnet else _snapshot_hashes(client)

    try:
        block_programs(client)
        client.torrents_add(urls=add_url, save_path=save_path)
    except Conflict409Error:
        return DownloadResponse(
            status="conflict",
            message="Torrent already exists in transfer list.",
        )

    torrent_hash = (
        _extract_hash(add_url) if is_magnet else _resolve_added_hash(client, pre_add_hashes)
    )

    if torrent_hash:
        app_cache.set(
            f"{MEDIA_TYPE_CACHE_PREFIX}{torrent_hash}",
            {
                "media_type": payload.media_type,
                "host_path": save_path,
                "tmdb_id": payload.tmdb_id,
            },
        )
    else:
        app_logger.warning(
            "Could not resolve BTIH hash for source; media_type metadata not cached. "
            "The completion webhook will backfill it. source_url=%r",
            payload.source_url,
        )

    return DownloadResponse(
        status="success",
        message=f"Torrent added to queue. Save path: {save_path}",
        torrent_hash=torrent_hash,
    )


@router.get(
    "/transfers",
    response_model=TransferInfoResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns the current state of all qBittorrent transfers.",
    responses=_QB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_get_transfers(request: Request) -> TransferInfoResponse:
    """Return a snapshot of all active qBittorrent transfers."""
    client: qbittorrentapi.Client | None = get_torrent_client()
    if not client:
        raise AppException(
            status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
            code=ErrorCode.QB_UNAVAILABLE,
            detail="qBittorrent client unavailable.",
        )

    transfers = get_active_transfers(client)
    return TransferInfoResponse(
        status="success",
        message="",
        data=transfers,
        is_connected=is_connected(client, transfers),
    )


@router.post(
    "/transfers/stop-seeding",
    response_model=DownloadResponse,
    status_code=fastapi_status.HTTP_202_ACCEPTED,
    summary="Changes the state of all seeding qBittorrent transfers to stopped.",
    responses=_QB_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_stop_seeding_transfers(request: Request) -> DownloadResponse:
    """Pause all torrents currently in the seeding state."""
    client: qbittorrentapi.Client | None = get_torrent_client()
    if not client:
        raise AppException(
            status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
            code=ErrorCode.QB_UNAVAILABLE,
            detail="qBittorrent client unavailable.",
        )

    stop_seeding_transfers(client)
    return DownloadResponse(status="success", message="All seeding transfers stopped.")


def _require_transfer(torrent_hash: str) -> qbittorrentapi.Client:
    """The qBittorrent client, or the structured 503 / 404 a per-hash action needs."""
    client: qbittorrentapi.Client | None = get_torrent_client()
    if not client:
        raise AppException(
            status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
            code=ErrorCode.QB_UNAVAILABLE,
            detail="qBittorrent client unavailable.",
        )
    if not has_transfer(client, torrent_hash):
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TRANSFER_NOT_FOUND,
            detail=f"No torrent with hash: {torrent_hash}",
        )
    return client


@router.post(
    "/transfers/{torrent_hash}/resume",
    response_model=DownloadResponse,
    status_code=fastapi_status.HTTP_202_ACCEPTED,
    summary="Resume one torrent (no-op if already running).",
    responses={
        404: {"model": ErrorResponse, "description": "No torrent with this hash."},
        **_QB_ERROR_RESPONSES,
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_resume_transfer(request: Request, torrent_hash: str) -> DownloadResponse:
    """Resume an errored or paused torrent so the completion hook can still fire."""
    client = _require_transfer(torrent_hash)
    resume_transfer(client, torrent_hash)
    return DownloadResponse(
        status="success", message="Transfer resumed.", torrent_hash=torrent_hash.lower()
    )


@router.delete(
    "/transfers/{torrent_hash}",
    response_model=DownloadResponse,
    status_code=fastapi_status.HTTP_202_ACCEPTED,
    summary="Remove one torrent from qBittorrent; delete its files only with delete_files=true.",
    responses={
        404: {"model": ErrorResponse, "description": "No torrent with this hash."},
        **_QB_ERROR_RESPONSES,
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_remove_transfer(
    request: Request, torrent_hash: str, delete_files: bool = False
) -> DownloadResponse:
    """Drop qBittorrent's handle on a download; with ``delete_files`` also its data."""
    client = _require_transfer(torrent_hash)
    remove_transfer(client, torrent_hash, delete_files=delete_files)
    outcome = "files deleted" if delete_files else "files kept"
    return DownloadResponse(
        status="success", message=f"Transfer removed; {outcome}.", torrent_hash=torrent_hash.lower()
    )


@router.get(
    "/transfers/{torrent_hash}/info",
    response_model=TransferHashInfo,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Returns cached media_type and save path metadata for a completed download.",
    responses={
        404: {"model": ErrorResponse, "description": "No cached metadata for this hash."},
        **_QB_ERROR_RESPONSES,
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def api_get_transfer_info(request: Request, torrent_hash: str) -> TransferHashInfo:
    """Look up the media_type and save path stored at download submission time."""
    cached = app_cache.get(f"{MEDIA_TYPE_CACHE_PREFIX}{torrent_hash.lower()}")
    if cached is None:
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TRANSFER_NOT_FOUND,
            detail=f"No cached metadata found for hash: {torrent_hash}",
        )

    return TransferHashInfo(
        media_type=cached["media_type"],
        host_path=cached["host_path"],
        tmdb_id=cached["tmdb_id"],
    )
