"""Whether a release name is for the title the user picked."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from medialab_contracts import MediaType
from pytest_mock import MockerFixture

from tests.test_routes_torrent_search import SEARCH_URL, _make_torrent, _patch_pipeline
from torrent_downloader.services.title_match import is_title_match, short_country_title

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


@pytest.mark.parametrize(
    ("name", "title", "year", "expected"),
    [
        ("Severance.S02E01.2025.1080p.WEB.H264", "Severance", 2022, True),
        ("Slow.Horses.S04.2024.1080p.WEB", "Slow Horses", 2022, True),
        ("Breaking Bad (2008-2013) Complete Series 1080p", "Breaking Bad", 2008, True),
        ("Doctor.Who.2023.S01E01.1080p.WEB", "Doctor Who", 2005, False),
        ("Doctor.Who.2005.S01E01.1080p.WEB", "Doctor Who", 2005, True),
        ("Boiling Point 2022 S01 1080p WEB", "Boiling Point", 2023, False),
        ("1923 S01E01 1080p WEB", "1923", 2022, True),
        ("The.Office.US.2005.S01E01.720p", "The Office", 2005, True),
    ],
)
def test_show_year_is_the_one_next_to_the_title(
    name: str, title: str, year: int, expected: bool
) -> None:
    assert is_title_match(name, [title], year, SHOW) is expected


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("[SubsPlease] One Piece - 1122 (1080p) [ABC].mkv", "One Piece"),
        ("[SubsPlease] One Piece - 999 (1080p) [ABC].mkv", "One Piece"),
        ("[Judas] Sousou no Frieren (01-28) [Batch]", "Sousou no Frieren"),
        ("Boiling Point COMPLETE 720p WEBRip", "Boiling Point"),
        ("Boiling Point The Complete First Season 720p", "Boiling Point"),
        ("Chernobyl MiniSeries 1080p BluRay", "Chernobyl"),
        ("The Traitors (US) S02E01 1080p WEB", "The Traitors (US)"),
        ("The.Traitors.US.S02E01.1080p.WEB", "The Traitors (US)"),
    ],
)
def test_release_styles_of_a_show(name: str, title: str) -> None:
    assert is_title_match(name, [title], None, SHOW)


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("Boiling Point COMPLETE BLURAY", "Boiling Point"),
        ("Dune.COMPLETE.MULTi.BLURAY", "Dune"),
        ("Dune.COMPLETE.NTSC.DVDR", "Dune"),
        ("Fargo.COMPLETE.2160p.UHD.BluRay", "Fargo"),
        ("Friends Complete Soundtrack", "Friends"),
        ("Naruto Complete OST FLAC", "Naruto"),
        ("Bleach Batch Movies 1-4", "Bleach"),
        ("The.Last.of.Us.Podcast.S01E01.1080p", "The Last of Us"),
        ("This Is Us Now S01E01 1080p", "This Is Us"),
        ("Shameless USS Enterprise S01E01", "Shameless (US)"),
    ],
)
def test_other_kinds_of_release_are_not_the_show(name: str, title: str) -> None:
    assert not is_title_match(name, [title], None, SHOW)


@pytest.mark.parametrize(("year", "expected"), [(1978, True), (2004, False)])
def test_year_after_a_complete_series_counts(year: int, expected: bool) -> None:
    name = "Battlestar Galactica The Complete Series (1978) 720p"
    assert is_title_match(name, ["Battlestar Galactica"], year, SHOW) is expected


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


def test_route_ignores_the_year_in_the_typed_spelling(
    client: TestClient, mocker: MockerFixture
) -> None:
    _patch_pipeline(mocker, RESULTS)
    flags = _flags(client, title="Something Else", year=2023, alt_query="Boiling Point 2023")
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


CZECH = ["CZ", "SK"]


@pytest.mark.parametrize(
    ("name", "title", "countries", "expected"),
    [
        # The country is the show's, or it is another show.
        ("Love Island US S06E01 1080p WEB h264-EDITH", "Love Island", CZECH, False),
        ("Love.Island.UK.S03E11.720p", "Love Island", CZECH, False),
        ("Love Island (US) S06 1080p", "Love Island", CZECH, False),
        ("Love Island US S03E11 720p HEVC", "Love Island", ["GB"], False),
        ("Love Island UK S03E11 720p", "Love Island", ["GB"], True),
        ("Love Island S03E11 HDTV x264-JIVE", "Love Island", ["GB"], True),
        ("Euphoria.US.S01.REPACK.1080p.AMZN.WEBRip", "Euphoria", ["US"], True),
        ("Euphoria US S02 COMPLETE 1080p WEBRip", "Euphoria", ["US"], True),
        ("Top.Gear.USA.S01E01.720p", "Top Gear", ["US"], True),
        ("Top.Gear.USA.S01E01.720p", "Top Gear", ["GB"], False),
        ("Love Island US 6x01 1080p", "Love Island", CZECH, False),
        ("Love Island US Series 6 Episode 1 1080p", "Love Island", CZECH, False),
        ("Love Island CZ S06E01 1080p", "Love Island", CZECH, True),
        ("The Traitors IE S01E02 1080p", "The Traitors", ["IE"], True),
        ("Money Heist AKA La Casa de Papel S01E01", "Money Heist", ["ES"], True),
        # A title that ends in a country goes by any spelling of it, never without.
        ("Love Island US S06E01 1080p WEB h264-EDITH", "Love Island USA", ["US"], True),
        ("Love Island USA S06E01 1080p", "Love Island USA", ["US"], True),
        ("Love Island (US) S06 1080p", "Love Island USA", ["US"], True),
        ("Love Island AU S02E01 720p", "Love Island Australia", ["AU"], True),
        ("Love Island S06E01 720p", "Love Island USA", ["US"], False),
        ("Love Island UK S06E01 720p", "Love Island USA", ["US"], False),
        ("Love Island Games S01E01 720p", "Love Island USA", ["US"], False),
        # Titles that only look like they end in one.
        ("This Is Us S01E01 720p", "This Is Us", ["US"], True),
        ("The Last of Us S01E01 1080p", "The Last of Us", ["US"], True),
        ("The Last of S01E01 1080p", "The Last of Us", ["US"], False),
        # Other shows that share words.
        ("Botched Up Bodies S01 720p NF WEBRip", "Botched", ["US"], False),
        ("Celebrity Botched Up Bodies S02E03 HDTV", "Botched", ["US"], False),
        ("12 Monkeys (2015) Season 1 S01 + Extras (1080p BluRay)", "12 12 12", ["US"], False),
    ],
)
def test_the_country_of_a_show(name: str, title: str, countries: list[str], expected: bool) -> None:
    assert is_title_match(name, [title], None, SHOW, countries=countries) is expected


def test_without_countries_a_country_does_not_matter() -> None:
    assert is_title_match("Love Island US S06E01", ["Love Island"], None, SHOW)


def test_a_title_without_letters_matches_nothing() -> None:
    assert not is_title_match("Love Island US S06E01", ["!!!"], None, SHOW, countries=["US"])


@pytest.mark.parametrize(
    ("title", "short"),
    [
        ("Love Island USA", "Love Island US"),
        ("Love Island Australia", "Love Island AU"),
        ("The Traitors (US)", None),
        ("This Is Us", None),
        ("Botched", None),
    ],
)
def test_short_country_title(title: str, short: str | None) -> None:
    assert short_country_title(title) == short
