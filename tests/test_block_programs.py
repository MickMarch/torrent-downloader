"""Program files never come with a download."""

import pytest
from fastapi.testclient import TestClient
from pytest_mock import MockerFixture

from torrent_downloader.services.qbittorrent import (
    EXCLUDED_FILES_ENABLED_KEY,
    EXCLUDED_FILES_KEY,
    PROGRAM_PATTERNS,
    block_programs,
)

MAGNET = "magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678&dn=Movie"


@pytest.fixture
def qb_client(mocker: MockerFixture):
    def _make(preferences: dict[str, object]):
        client = mocker.MagicMock()
        client.app_preferences.return_value = preferences
        return client

    return _make


def test_programs_are_blocked_and_own_patterns_stay(qb_client) -> None:
    client = qb_client({EXCLUDED_FILES_ENABLED_KEY: False, EXCLUDED_FILES_KEY: "*.nfo\n*.exe\n"})
    block_programs(client)
    sent = client.app_set_preferences.call_args.args[0]
    assert sent[EXCLUDED_FILES_ENABLED_KEY] is True
    patterns = sent[EXCLUDED_FILES_KEY].split("\n")
    assert patterns[:2] == ["*.nfo", "*.exe"]
    assert set(PROGRAM_PATTERNS) <= set(patterns)
    assert len(patterns) == len(set(patterns))


def test_nothing_is_written_when_it_is_set(qb_client) -> None:
    client = qb_client(
        {EXCLUDED_FILES_ENABLED_KEY: True, EXCLUDED_FILES_KEY: "\n".join(PROGRAM_PATTERNS)}
    )
    block_programs(client)
    client.app_set_preferences.assert_not_called()


def test_it_happens_before_a_torrent_is_added(
    client: TestClient, qb_client, mocker: MockerFixture
) -> None:
    router = "torrent_downloader.routers.transfers"
    mocker.patch(f"{router}.config", media_mount_path="/media")
    qb = qb_client({})
    mocker.patch(f"{router}.get_torrent_client", return_value=qb)
    mocker.patch(f"{router}.is_vpn_bound", return_value=True)
    body = {"source_url": MAGNET, "media_type": "movie", "tmdb_id": 1}

    client.post("/api/v1/download", json=body)

    names = [call[0] for call in qb.method_calls]
    assert names.index("app_set_preferences") < names.index("torrents_add")


def test_a_folder_named_after_a_site_is_not_blocked() -> None:
    # qBittorrent matches the names of folders as well.
    assert "*.com" not in PROGRAM_PATTERNS
