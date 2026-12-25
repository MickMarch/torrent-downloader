"""Discover lists that are not genres: when each is shown and what it asks TMDB."""

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from medialab_contracts import DiscoverList, MediaType
from pytest_mock import MockerFixture

from torrent_downloader.services import tmdb
from torrent_downloader.services.discover_lists import lists_on

URL = "/api/v1/discover"
GENRE_LIST = {"genres": [{"id": 28, "name": "Action"}]}


def _raw(*ids: int) -> list[dict[str, Any]]:
    return [{"id": n, "title": f"Movie {n}", "name": f"Show {n}"} for n in ids]


@pytest.fixture
def asked(mocker: MockerFixture) -> Any:
    mocker.patch.object(tmdb, "app_cache", mocker.MagicMock(get=mocker.Mock(return_value=None)))
    mocker.patch.object(tmdb, "_today", return_value="2026-12-24")
    mocker.patch.object(tmdb, "_local_date", return_value=date(2026, 12, 24))
    page = {"results": _raw(1, 2), "page": 1, "total_pages": 3}
    return mocker.patch.object(tmdb, "_tmdb_get", return_value=page)


@pytest.mark.parametrize(
    ("day", "season"),
    [
        ((1, 1), DiscoverList.WINTER),
        ((1, 31), DiscoverList.WINTER),
        ((2, 1), DiscoverList.VALENTINES),
        ((2, 14), DiscoverList.VALENTINES),
        ((2, 15), DiscoverList.WINTER),
        ((3, 19), DiscoverList.WINTER),
        ((3, 20), None),
        ((6, 20), None),
        ((6, 21), DiscoverList.SUMMER),
        ((8, 31), DiscoverList.SUMMER),
        ((9, 1), None),
        ((10, 1), DiscoverList.HALLOWEEN),
        ((10, 31), DiscoverList.HALLOWEEN),
        ((11, 1), None),
        ((11, 19), None),
        ((11, 20), DiscoverList.CHRISTMAS),
        ((12, 31), DiscoverList.CHRISTMAS),
    ],
)
def test_the_season_of_a_day(day: tuple[int, int], season: DiscoverList | None) -> None:
    expected = [DiscoverList.TRENDING, *([season] if season else []), DiscoverList.KIDS]
    assert lists_on(date(2027, *day), MediaType.MOVIE) == expected


@pytest.mark.parametrize("day", [(1, 5), (2, 10), (7, 1)])
def test_shows_have_no_list_for_a_season_with_few(day: tuple[int, int]) -> None:
    offered = lists_on(date(2027, *day), MediaType.SHOW)
    assert offered == [DiscoverList.TRENDING, DiscoverList.KIDS]


@pytest.mark.parametrize(
    ("media_type", "listing", "expected"),
    [
        ("movie", "christmas", {"with_keywords": 207317}),
        ("show", "christmas", {"with_keywords": 207317, "vote_count.gte": 20}),
        ("movie", "halloween", {"with_keywords": 3335}),
        ("movie", "summer", {"with_keywords": "13088|14714", "without_genres": 27}),
        ("movie", "winter", {"with_keywords": "1442|10794", "without_keywords": 207317}),
        ("movie", "kids", {"with_genres": 10751, "certification": "G|PG"}),
        ("show", "kids", {"with_genres": 10762}),
    ],
)
def test_what_a_list_asks(
    client: TestClient, asked: Any, media_type: str, listing: str, expected: dict[str, Any]
) -> None:
    response = client.get(f"{URL}/{media_type}", params={"list": listing, "page": 2})
    assert response.status_code == 200
    path, params = asked.call_args.args
    assert path == f"discover/{'movie' if media_type == 'movie' else 'tv'}"
    assert params["page"] == 2 and params["sort_by"] == "popularity.desc"
    assert expected.items() <= params.items()


def test_valentines_takes_from_popular_and_classics_in_turn(client: TestClient, asked: Any) -> None:
    asked.side_effect = [
        {"results": _raw(1, 2, 3), "total_pages": 9},
        {"results": _raw(8, 1), "total_pages": 4},
    ]
    body = client.get(f"{URL}/movie", params={"list": "valentines"}).json()
    assert [item["tmdb_id"] for item in body["items"]] == [1, 8, 2, 3]
    assert body["total_pages"] == 9
    popular, classics = (call.args[1] for call in asked.call_args_list)
    assert (popular["sort_by"], classics["sort_by"]) == ("popularity.desc", "vote_average.desc")
    for params in (popular, classics):
        assert params["with_genres"] == 10749
        assert params["with_release_type"] == "4|5"
        assert params["release_date.lte"] == "2026-12-24"


def test_trending_by_name_is_trending(client: TestClient, asked: Any) -> None:
    client.get(f"{URL}/movie", params={"list": "trending"})
    assert asked.call_args.args[0] == "trending/movie/week"


@pytest.mark.parametrize(
    ("media_type", "params"),
    [
        ("movie", {"list": "kids", "genre": 28}),
        ("movie", {"list": "kids", "released": True}),
        ("show", {"list": "valentines"}),
        ("movie", {"list": "easter"}),
    ],
)
def test_a_list_that_cannot_be_asked_for(
    client: TestClient, asked: Any, media_type: str, params: dict[str, Any]
) -> None:
    assert client.get(f"{URL}/{media_type}", params=params).status_code == 422
    asked.assert_not_called()


def test_the_genre_list_names_todays_lists(client: TestClient, asked: Any) -> None:
    asked.return_value = GENRE_LIST
    body = client.get(f"{URL}/movie/genres").json()
    assert body["lists"] == ["trending", "christmas", "kids"]


def test_cached_genres_still_follow_the_calendar(client: TestClient, mocker: MockerFixture) -> None:
    cached = {**GENRE_LIST, "lists": ["trending", "christmas", "kids"]}
    mocker.patch.object(tmdb, "app_cache", mocker.MagicMock(get=mocker.Mock(return_value=cached)))
    mocker.patch.object(tmdb, "_local_date", return_value=date(2027, 4, 1))
    assert client.get(f"{URL}/movie/genres").json()["lists"] == ["trending", "kids"]


def test_the_season_ends_at_midnight_at_home(mocker: MockerFixture) -> None:
    evening = datetime(2027, 2, 14, 19, 30, tzinfo=timezone(timedelta(hours=-5)))
    clock = mocker.patch.object(tmdb, "datetime")
    clock.now.return_value.astimezone.return_value = evening
    assert evening.astimezone(UTC).day == 15
    assert DiscoverList.VALENTINES in lists_on(tmdb._local_date(), MediaType.MOVIE)
