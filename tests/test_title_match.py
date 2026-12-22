"""Whether a release name is for the title the user picked."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from medialab_contracts import MediaType
from pytest_mock import MockerFixture

from tests.test_routes_torrent_search import SEARCH_URL, _make_torrent, _patch_pipeline
from torrent_downloader.services.title_match import is_title_match

SHOW = MediaType.SHOW
MOVIE = MediaType.MOVIE


@pytest.mark.parametrize(
    "name",
    [
        "Boiling Point 2023 S01 COMPLETE 720p iP WEBRip x264-GalaxyTV",
        "Boiling.Point.2023.S01.COMPLETE.720p.iP.WEBRip.x264-GalaxyTV",
        "Boiling Point S01 WEBRip AAC2 0 x264-CRiMSON[eztv re]",
        "Boiling Point 2023 S01E04 1080p WEBRip X264-SKYFiRE[TGx]",
        "Boiling Point Complete Series 1080p",
    ],
)
def test_the_picked_show_matches(name: str) -> None:
    assert is_title_match(name, ["Boiling Point"], 2023, SHOW)


@pytest.mark.parametrize(
    "name",
    [
        "Boiling Point 2021 1080p WEBRip 1400MB DD5 1 x264",
        "Boiling Point (1990)",
        "Boiling Point 1080p WEBRip",
        "Boiling Point XXX 720p WEBRiP MP4 64",
        "Bering Sea Gold S19E05 Boiling Point 1080p HEVC x265-MeGusta",
        "A Small Light S01E06 Boiling Point 1080p AMZN WEBRip DDP5 1 x264-NTb",
        "Tech N9ne - Boiling Point (EP iTunes) [iPirate]",
        "Below Deck Sailing Yacht S05E15 Past the Boiling Point 720p AMZN WEB-DL",
        "",
    ],
)
def test_other_releases_do_not(name: str) -> None:
    assert not is_title_match(name, ["Boiling Point"], 2023, SHOW)


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("Law and Order S01E01 720p", "Law & Order"),
        ("Marvels.Agents.of.SHIELD.S01E01.720p", "Marvel's Agents of S.H.I.E.L.D."),
        ("Pokemon S01E01 1080p", "Pokémon"),
        ("The Office US S01-S09 1080p BluRay", "The Office"),
        ("[SubsPlease] Sousou no Frieren - 05 (1080p) [ABC].mkv", "Sousou no Frieren"),
        ("1923 S01E01 1080p WEB", "1923"),
    ],
)
def test_spelling_differences_still_match(name: str, title: str) -> None:
    assert is_title_match(name, [title], None, SHOW)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Boiling Point 2021 1080p WEBRip", True),
        ("Boiling Point (2020) 720p", True),
        ("Boiling Point 1080p WEBRip", True),
        ("Boiling Point (1990)", False),
        ("Boiling Point 2021 S01E01 1080p", False),
    ],
)
def test_movie_year_tolerance(name: str, expected: bool) -> None:
    assert is_title_match(name, ["Boiling Point"], 2021, MOVIE) is expected


def test_any_spelling_counts() -> None:
    titles = ["Lee Cronin's The Mummy", "The Mummy"]
    assert is_title_match("The.Mummy.2026.1080p.WEB", titles, 2026, MOVIE)


RESULTS: list[dict[str, Any]] = [
    _make_torrent("Bering Sea Gold S19E05 Boiling Point 1080p", 95, "magnet:?xt=urn:btih:aaa"),
    _make_torrent("Boiling Point 2023 S01E04 1080p WEBRip", 10, "magnet:?xt=urn:btih:bbb"),
]


def _flags(client: TestClient, **params: Any) -> list[bool | None]:
    base = {"query": "Boiling Point", "media_type": "show"}
    data = client.get(SEARCH_URL, params={**base, **params}).json()["data"]
    return [result["titleMatch"] for result in data["1080p"]]


def test_route_marks_results(client: TestClient, mocker: MockerFixture) -> None:
    _patch_pipeline(mocker, RESULTS)
    assert _flags(client, title="Boiling Point", year=2023) == [False, True]


def test_route_counts_the_typed_spelling(client: TestClient, mocker: MockerFixture) -> None:
    _patch_pipeline(mocker, RESULTS)
    flags = _flags(client, title="Something Else", year=2023, alt_query="Boiling Point")
    assert flags == [False, True]


def test_route_leaves_results_unmarked_without_a_title(
    client: TestClient, mocker: MockerFixture
) -> None:
    _patch_pipeline(mocker, RESULTS)
    assert _flags(client) == [None, None]


def test_results_of_both_spellings_are_ranked_together(
    client: TestClient, mocker: MockerFixture
) -> None:
    first = [_make_torrent("Show S01-S03 1080p", 50, "magnet:?xt=urn:btih:pack")]
    second = [
        _make_torrent("Show S01 1080p A", 5, "magnet:?xt=urn:btih:low"),
        _make_torrent("Show S01 1080p B", 9, "magnet:?xt=urn:btih:high"),
    ]
    _patch_pipeline(mocker, [])
    mocker.patch(
        "torrent_downloader.routers.search.filter_and_sort_results", side_effect=[first, second]
    )
    params = {"query": "Show", "alt_query": "Other", "media_type": "show", "season": 1}
    data = client.get(SEARCH_URL, params=params).json()["data"]
    assert [result["nbSeeders"] for result in data["1080p"]] == [9, 5, 50]
