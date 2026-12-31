"""Tests for /download save-path resolution, hash caching, and /transfers/{hash}/info."""

import pytest
from fastapi.testclient import TestClient
from pytest_mock import MockerFixture

from torrent_downloader.core.errors import ErrorCode
from torrent_downloader.services.source import ScrapeFailure

MOVIE_MAGNET = "magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678&dn=Movie"
SHOW_MAGNET = "magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF1234567890ABCDEF12&dn=Show"
TMDB_ID = 27205


def _download_body(source_url: str, media_type: str, **extra: object) -> dict[str, object]:
    return {"source_url": source_url, "media_type": media_type, "tmdb_id": TMDB_ID, **extra}


@pytest.fixture(autouse=True)
def patch_media_mount_path(mocker: MockerFixture):
    mocker.patch("torrent_downloader.routers.transfers.config", media_mount_path="/media")


@pytest.fixture(autouse=True)
def clear_cache():
    from torrent_downloader.core.cache import app_cache

    app_cache.clear()
    yield
    app_cache.clear()


class TestDownloadResolvesSavePath:
    def test_movie_media_type_appends_movies_subdir(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(MOVIE_MAGNET, "movie"))

        mock_client.torrents_add.assert_called_once_with(
            urls=MOVIE_MAGNET, save_path="/media/_incoming/Movies"
        )

    def test_show_media_type_appends_shows_subdir(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(SHOW_MAGNET, "show"))

        mock_client.torrents_add.assert_called_once_with(
            urls=SHOW_MAGNET, save_path="/media/_incoming/Shows"
        )

    def test_dry_run_does_not_call_torrents_add(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        response = client.post(
            "/api/v1/download", json=_download_body(MOVIE_MAGNET, "movie", dry_run=True)
        )

        mock_client.torrents_add.assert_not_called()
        assert response.status_code == 202


class TestDownloadCachesHashMetadata:
    def test_successful_add_stores_media_type_save_path_and_tmdb_id(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(MOVIE_MAGNET, "movie"))

        from torrent_downloader.core.cache import app_cache

        cached = app_cache.get("media_type:1234567890abcdef1234567890abcdef12345678")
        assert cached == {
            "media_type": "movie",
            "host_path": "/media/_incoming/Movies",
            "tmdb_id": TMDB_ID,
        }

    def test_hash_extracted_and_normalised_to_lowercase(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(SHOW_MAGNET, "show"))

        from torrent_downloader.core.cache import app_cache

        cached = app_cache.get("media_type:abcdef1234567890abcdef1234567890abcdef12")
        assert cached == {
            "media_type": "show",
            "host_path": "/media/_incoming/Shows",
            "tmdb_id": TMDB_ID,
        }

    def test_unparseable_hash_logs_warning_and_skips_cache(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mock_logger = mocker.patch("torrent_downloader.routers.transfers.app_logger")

        client.post("/api/v1/download", json=_download_body("magnet:?dn=NoHash", "movie"))

        mock_logger.warning.assert_called_once()

    def test_dry_run_does_not_cache(self, client: TestClient, mocker: MockerFixture) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(MOVIE_MAGNET, "movie", dry_run=True))

        from torrent_downloader.core.cache import app_cache

        assert app_cache.get("media_type:1234567890abcdef1234567890abcdef12345678") is None


TORRENT_URL = "https://www.torlock.com/tor/1924049.torrent"
READBACK_HASH = "fedcba0987654321fedcba0987654321fedcba09"


def _torrent(hash_: str):
    from types import SimpleNamespace

    return SimpleNamespace(hash=hash_, get=lambda k, d=None: {"hash": hash_}.get(k, d))


class TestDownloadTorrentFileUrl:
    def test_torrent_url_passed_directly_to_torrents_add(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        # Snapshot diff: empty before, the new hash after.
        mock_client.torrents_info.side_effect = [[], [_torrent(READBACK_HASH)]]
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(TORRENT_URL, "show"))

        mock_client.torrents_add.assert_called_once_with(
            urls=TORRENT_URL, save_path="/media/_incoming/Shows"
        )

    def test_readback_hash_used_as_cache_key(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mock_client.torrents_info.side_effect = [[], [_torrent(READBACK_HASH)]]
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        client.post("/api/v1/download", json=_download_body(TORRENT_URL, "show"))

        from torrent_downloader.core.cache import app_cache

        cached = app_cache.get(f"media_type:{READBACK_HASH}")
        assert cached == {
            "media_type": "show",
            "host_path": "/media/_incoming/Shows",
            "tmdb_id": TMDB_ID,
        }

    def test_response_carries_the_readback_hash(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mock_client.torrents_info.side_effect = [[], [_torrent(READBACK_HASH)]]
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        response = client.post("/api/v1/download", json=_download_body(TORRENT_URL, "show"))

        assert response.json()["torrent_hash"] == READBACK_HASH

    def test_empty_snapshot_diff_logs_and_skips_cache(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        # qB deduped an already-present torrent: no new hash appears.
        existing = _torrent(READBACK_HASH)
        mock_client.torrents_info.side_effect = [[existing], [existing]]
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mock_logger = mocker.patch("torrent_downloader.routers.transfers.app_logger")

        response = client.post("/api/v1/download", json=_download_body(TORRENT_URL, "show"))

        from torrent_downloader.core.cache import app_cache

        assert app_cache.get(f"media_type:{READBACK_HASH}") is None
        assert response.json()["torrent_hash"] is None
        mock_logger.warning.assert_called_once()


DETAILS_PAGE = "https://www.limetorrents.lol/Foo-torrent-123.html"
SCRAPED_MAGNET = "magnet:?xt=urn:btih:612c3d851d51d36830bf6d439e63e66967508044&dn=Foo"
SCRAPED_HASH = "612c3d851d51d36830bf6d439e63e66967508044"


class TestDownloadHtmlPageUrl:
    def test_scrapes_magnet_then_adds_it(self, client: TestClient, mocker: MockerFixture) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mocker.patch(
            "torrent_downloader.routers.transfers.scrape_magnet_from_page",
            return_value=SCRAPED_MAGNET,
        )

        client.post("/api/v1/download", json=_download_body(DETAILS_PAGE, "show"))

        # The scraped magnet is what gets added - never the HTML page URL.
        mock_client.torrents_add.assert_called_once_with(
            urls=SCRAPED_MAGNET, save_path="/media/_incoming/Shows"
        )

    def test_hash_parsed_from_scraped_magnet(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mocker.patch(
            "torrent_downloader.routers.transfers.scrape_magnet_from_page",
            return_value=SCRAPED_MAGNET,
        )

        response = client.post("/api/v1/download", json=_download_body(DETAILS_PAGE, "show"))

        assert response.json()["torrent_hash"] == SCRAPED_HASH
        from torrent_downloader.core.cache import app_cache

        assert app_cache.get(f"media_type:{SCRAPED_HASH}") is not None
        mock_client.torrents_info.assert_not_called()

    def test_page_without_magnet_is_422_invalid_input(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mocker.patch(
            "torrent_downloader.routers.transfers.scrape_magnet_from_page",
            return_value=ScrapeFailure.NO_MAGNET,
        )

        response = client.post("/api/v1/download", json=_download_body(DETAILS_PAGE, "movie"))

        assert response.status_code == 422
        assert response.json()["code"] == ErrorCode.INVALID_INPUT.value
        mock_client.torrents_add.assert_not_called()

    def test_unreachable_page_is_503_source_unreachable(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        # The request was valid; the source page could not be fetched. The
        # caller must learn that a retry is worth it.
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)
        mocker.patch(
            "torrent_downloader.routers.transfers.scrape_magnet_from_page",
            return_value=ScrapeFailure.UNREACHABLE,
        )

        response = client.post("/api/v1/download", json=_download_body(DETAILS_PAGE, "movie"))

        assert response.status_code == 503
        body = response.json()
        assert body["code"] == ErrorCode.SOURCE_UNREACHABLE.value
        assert "retr" in body["detail"].lower()
        mock_client.torrents_add.assert_not_called()


class TestMagnetResponseHash:
    def test_magnet_response_carries_parsed_hash(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_client = mocker.MagicMock()
        mocker.patch(
            "torrent_downloader.routers.transfers.get_torrent_client", return_value=mock_client
        )
        mocker.patch("torrent_downloader.routers.transfers.is_vpn_bound", return_value=True)

        response = client.post("/api/v1/download", json=_download_body(MOVIE_MAGNET, "movie"))

        assert response.json()["torrent_hash"] == "1234567890abcdef1234567890abcdef12345678"
        # magnet path never needs a qB readback
        mock_client.torrents_info.assert_not_called()


class TestTransferInfoEndpoint:
    def test_returns_cached_metadata_for_known_hash(self, client: TestClient) -> None:
        from torrent_downloader.core.cache import app_cache

        app_cache.set(
            "media_type:abc123",
            {
                "media_type": "movie",
                "host_path": "/media/_incoming/Movies",
                "tmdb_id": TMDB_ID,
            },
        )

        response = client.get("/api/v1/transfers/abc123/info")

        assert response.status_code == 200
        body = response.json()
        assert body["media_type"] == "movie"
        assert body["host_path"] == "/media/_incoming/Movies"
        assert body["tmdb_id"] == TMDB_ID
        assert set(body.keys()) == {"media_type", "host_path", "tmdb_id"}

    def test_returns_404_for_unknown_hash(self, client: TestClient) -> None:
        response = client.get("/api/v1/transfers/unknownhash/info")
        assert response.status_code == 404

    def test_404_body_has_transfer_not_found_code(self, client: TestClient) -> None:
        body = client.get("/api/v1/transfers/unknownhash/info").json()
        assert body["code"] == ErrorCode.TRANSFER_NOT_FOUND.value

    def test_hash_lookup_is_case_insensitive(self, client: TestClient) -> None:
        from torrent_downloader.core.cache import app_cache

        app_cache.set(
            "media_type:abc123",
            {"media_type": "show", "host_path": "/media/_incoming/Shows", "tmdb_id": TMDB_ID},
        )

        response = client.get("/api/v1/transfers/ABC123/info")

        assert response.status_code == 200
        assert response.json()["media_type"] == "show"


class TestPerHashActions:
    def _client(self, mocker, *, known: bool):
        qb = mocker.MagicMock()
        qb.torrents_info.return_value = [{"hash": "abc123"}] if known else []
        mocker.patch("torrent_downloader.routers.transfers.get_torrent_client", return_value=qb)
        return qb

    def test_resume_calls_qbittorrent_for_that_hash(self, client, mocker):
        qb = self._client(mocker, known=True)
        resp = client.post("/api/v1/transfers/ABC123/resume")
        assert resp.status_code == 202
        qb.torrents_resume.assert_called_once_with(torrent_hashes="abc123")

    def test_resume_unknown_hash_is_404(self, client, mocker):
        qb = self._client(mocker, known=False)
        resp = client.post("/api/v1/transfers/abc123/resume")
        assert resp.status_code == 404
        assert resp.json()["code"] == "TRANSFER_NOT_FOUND"
        qb.torrents_resume.assert_not_called()

    def test_delete_removes_torrent_but_keeps_files(self, client, mocker):
        qb = self._client(mocker, known=True)
        resp = client.delete("/api/v1/transfers/abc123")
        assert resp.status_code == 202
        qb.torrents_delete.assert_called_once_with(torrent_hashes="abc123", delete_files=False)

    def test_delete_with_files_forwards_the_flag(self, client, mocker):
        qb = self._client(mocker, known=True)
        resp = client.delete("/api/v1/transfers/abc123?delete_files=true")
        assert resp.status_code == 202
        assert "files deleted" in resp.json()["message"]
        qb.torrents_delete.assert_called_once_with(torrent_hashes="abc123", delete_files=True)

    def test_delete_unknown_hash_is_404(self, client, mocker):
        qb = self._client(mocker, known=False)
        resp = client.delete("/api/v1/transfers/abc123")
        assert resp.status_code == 404
        qb.torrents_delete.assert_not_called()

    def test_actions_503_when_qbittorrent_unavailable(self, client, mocker):
        mocker.patch("torrent_downloader.routers.transfers.get_torrent_client", return_value=None)
        assert client.post("/api/v1/transfers/abc123/resume").status_code == 503
        assert client.delete("/api/v1/transfers/abc123").status_code == 503


class TestTransfersContentPath:
    def test_transfer_carries_qbittorrent_content_path(self, client, mocker):
        qb = mocker.MagicMock()
        qb.torrents_info.return_value = [
            {
                "name": "Movie Name (2021) [1080p] [5 1]",
                "size": 10,
                "progress": 1.0,
                "hash": "abc",
                "state": "stoppedUP",
                "dlspeed": 0,
                "upspeed": 0,
                "eta": 0,
                "save_path": "F:\Media\Movies",
                "content_path": "F:\Media\Movies\Movie Name (2021) [1080p] [5.1]",
            }
        ]
        mocker.patch("torrent_downloader.routers.transfers.get_torrent_client", return_value=qb)
        body = client.get("/api/v1/transfers").json()
        assert body["data"][0]["content_path"].endswith("[5.1]")


class TestStagingSavePath:
    def test_downloads_land_under_the_staging_subdir(self, mocker):
        from medialab_contracts import MEDIA_TYPE_SUBDIRS, STAGING_SUBDIR, MediaType

        from torrent_downloader.routers.transfers import _resolve_save_path

        mocker.patch("torrent_downloader.routers.transfers.config.media_mount_path", "/media")
        for media_type in MediaType:
            path = _resolve_save_path(media_type)
            assert path == "/media/" + STAGING_SUBDIR + "/" + MEDIA_TYPE_SUBDIRS[media_type]

    def test_join_uses_forward_slashes_and_tolerates_a_trailing_slash(self, mocker):
        from medialab_contracts import MediaType

        from torrent_downloader.routers.transfers import _resolve_save_path

        mocker.patch("torrent_downloader.routers.transfers.config.media_mount_path", "/media/")
        path = _resolve_save_path(MediaType.MOVIE)
        assert path == "/media/_incoming/Movies"
        assert "\\" not in path

    def test_unconfigured_mount_path_is_a_clear_500(self, mocker):
        from medialab_contracts import MediaType

        from torrent_downloader.core.errors import AppException
        from torrent_downloader.routers.transfers import _resolve_save_path

        mocker.patch("torrent_downloader.routers.transfers.config.media_mount_path", None)
        with pytest.raises(AppException) as excinfo:
            _resolve_save_path(MediaType.MOVIE)
        assert excinfo.value.code == ErrorCode.INTERNAL_ERROR
        assert "MEDIA_MOUNT_PATH" in excinfo.value.detail


@pytest.mark.parametrize(
    ("raw", "told"),
    [
        # Without its list of files: nobody was ever seen.
        (
            {"num_complete": 0, "num_seeds": 0, "last_activity": 400, "added_on": 400},
            (0, 0.0, 600),
        ),
        # The trackers did not say, but somebody is connected.
        ({"num_complete": -1, "num_seeds": 2, "last_activity": 900, "added_on": 1}, (2, 0.0, 100)),
        ({"num_complete": -1, "num_seeds": 0, "last_activity": -1, "added_on": 700}, (0, 0.0, 300)),
        ({}, (0, 0.0, None)),
    ],
)
def test_transfers_say_who_shares_them(client, mocker, raw, told) -> None:
    mocker.patch("torrent_downloader.services.qbittorrent.time.time", return_value=1000)
    qb = mocker.MagicMock()
    qb.torrents_info.return_value = [{"hash": "abc", "availability": 0.0} | raw]
    mocker.patch("torrent_downloader.routers.transfers.get_torrent_client", return_value=qb)
    [transfer] = client.get("/api/v1/transfers").json()["data"]
    assert (transfer["seeders"], transfer["availability"], transfer["idle_seconds"]) == told


@pytest.mark.parametrize(
    ("status", "idle", "trackers", "expected"),
    [
        ("firewalled", 9000, [("udp://a", 4), ("udp://b", 2)], True),
        ("connected", 60, [("udp://a", 4)], True),
        # Without a network everything else can still look fine.
        ("connected", 9000, [("** [DHT] **", 2), ("udp://a", 4)], False),
        ("disconnected", 60, [("udp://a", 2)], False),
    ],
)
def test_transfers_say_if_there_is_a_connection(
    client, mocker, status, idle, trackers, expected
) -> None:
    mocker.patch("torrent_downloader.services.qbittorrent.time.time", return_value=10_000)
    qb = mocker.MagicMock()
    qb.torrents_info.return_value = [{"hash": "abc", "last_activity": 10_000 - idle}]
    qb.transfer_info.return_value = {"connection_status": status}
    qb.torrents_trackers.return_value = [{"url": u, "status": s} for u, s in trackers]
    mocker.patch("torrent_downloader.routers.transfers.get_torrent_client", return_value=qb)
    assert client.get("/api/v1/transfers").json()["is_connected"] is expected
