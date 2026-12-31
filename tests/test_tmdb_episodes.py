"""Service tests for the TMDB series episode listing."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import diskcache
import pytest
import requests
from fastapi.testclient import TestClient
from medialab_contracts import MediaType, SeriesEpisodesResponse
from pytest_mock import MockerFixture

from torrent_downloader.services import tmdb
from torrent_downloader.services.tmdb import (
    TMDB_APPEND_MAX_SEASONS,
    TmdbUnavailableError,
    get_series_episodes,
    get_show_identity,
    get_show_origin,
)

SERIES_ID = 1396
# Season N of the fixture show airs in FIRST_YEAR + N - 1.
FIRST_YEAR = 2008
SPECIALS_SEASON = 0
BEYOND_APPEND_LIMIT = TMDB_APPEND_MAX_SEASONS + 1
# The series summary is always fetched first; season fetches come after it.
SUMMARY_CALL = 1
# A show within the append limit costs the summary plus one appended call.
SMALL_SHOW_CALLS = SUMMARY_CALL + 1


def _episode(season: int, episode: int, **overrides: Any) -> dict[str, Any]:
    return {
        "season_number": season,
        "episode_number": episode,
        "name": f"S{season}E{episode}",
        "air_date": f"{FIRST_YEAR + season - 1}-01-{episode:02d}",
        "overview": f"Episode {episode} of season {season}.",
        "still_path": f"/s{season}e{episode}.jpg",
        "runtime": 47,
        **overrides,
    }


def _season_summary(season: int, episode_count: int) -> dict[str, Any]:
    return {
        "season_number": season,
        "name": f"Season {season}",
        "episode_count": episode_count,
        "air_date": f"{FIRST_YEAR + season - 1}-01-01",
        "poster_path": f"/season{season}.jpg",
        "overview": f"Season {season} overview.",
    }


def _season_detail(season: int, episodes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"season_number": season, "episodes": episodes}


SEASON_ONE_EPISODES = [_episode(1, 1), _episode(1, 2)]
SEASON_TWO_EPISODES = [_episode(2, 1, air_date=""), _episode(2, 2)]
NEXT_EPISODE = _episode(3, 1, air_date="2030-01-01", still_path=None, runtime=None)

SERIES_PAYLOAD: dict[str, Any] = {
    "id": SERIES_ID,
    "status": "Returning Series",
    "next_episode_to_air": NEXT_EPISODE,
    "seasons": [
        _season_summary(SPECIALS_SEASON, 3),
        _season_summary(1, 2),
        _season_summary(2, 2),
    ],
    "season/1": _season_detail(1, SEASON_ONE_EPISODES),
    "season/2": _season_detail(2, SEASON_TWO_EPISODES),
    "season/0": _season_detail(SPECIALS_SEASON, [_episode(SPECIALS_SEASON, 1)]),
}


def _response(payload: dict[str, Any], status_code: int = 200) -> MagicMock:
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    return response


@pytest.fixture
def cache(tmp_path: Path, mocker: MockerFixture) -> Iterator[diskcache.Cache]:
    temp_cache = diskcache.Cache(str(tmp_path / "cache"))
    mocker.patch.object(tmdb, "app_cache", temp_cache)
    mocker.patch("torrent_downloader.routers.system.app_cache", temp_cache)
    yield temp_cache
    temp_cache.close()


@pytest.fixture(autouse=True)
def tmdb_config(mocker: MockerFixture) -> None:
    mocker.patch.object(tmdb.config, "tmdb_api_key", "tmdb-test-key")
    mocker.patch.object(tmdb.config, "target_language", "en")
    mocker.patch.object(tmdb.config, "discover_cache_seconds", 86400)


def _url_and_params(call: Any) -> tuple[str, dict[str, Any]]:
    return call.args[0], call.kwargs["params"]


def _mock_get(mocker: MockerFixture, payload: dict[str, Any], status_code: int = 200) -> MagicMock:
    return mocker.patch.object(tmdb.requests, "get", return_value=_response(payload, status_code))


def _large_series(season_count: int) -> dict[str, Any]:
    return {
        "id": SERIES_ID,
        "status": "Ended",
        "next_episode_to_air": None,
        "seasons": [_season_summary(n, 1) for n in range(1, season_count + 1)],
    }


def _large_series_get(season_count: int) -> Any:
    """Answers ``tv/{id}`` with the summary and ``tv/{id}/season/{n}`` per season."""

    def fake_get(url: str, params: dict[str, Any], timeout: int) -> MagicMock:
        if url.endswith(f"/tv/{SERIES_ID}"):
            return _response(_large_series(season_count))
        season = int(url.rsplit("/", 1)[-1])
        return _response(_season_detail(season, [_episode(season, 1)]))

    return fake_get


class TestRequests:
    def test_small_show_appends_every_season_to_one_series_call(
        self, cache, mocker: MockerFixture
    ) -> None:
        mock_get = _mock_get(mocker, SERIES_PAYLOAD)
        get_series_episodes(SERIES_ID)
        assert mock_get.call_count == SMALL_SHOW_CALLS
        summary_url, summary_params = _url_and_params(mock_get.call_args_list[0])
        assert summary_url.endswith(f"/tv/{SERIES_ID}")
        assert "append_to_response" not in summary_params
        url, params = _url_and_params(mock_get.call_args_list[1])
        assert url.endswith(f"/tv/{SERIES_ID}")
        assert params["append_to_response"] == "season/1,season/2"
        assert params["language"] == "en"
        assert params["api_key"] == "tmdb-test-key"

    def test_append_limit_is_inclusive(self, cache, mocker: MockerFixture) -> None:
        payload = _large_series(TMDB_APPEND_MAX_SEASONS)
        for n in range(1, TMDB_APPEND_MAX_SEASONS + 1):
            payload[f"season/{n}"] = _season_detail(n, [_episode(n, 1)])
        mock_get = _mock_get(mocker, payload)
        result = get_series_episodes(SERIES_ID)
        assert mock_get.call_count == SMALL_SHOW_CALLS
        assert len(result.episodes) == TMDB_APPEND_MAX_SEASONS

    def test_large_show_fetches_each_season_separately(self, cache, mocker: MockerFixture) -> None:
        mock_get = mocker.patch.object(
            tmdb.requests, "get", side_effect=_large_series_get(BEYOND_APPEND_LIMIT)
        )
        result = get_series_episodes(SERIES_ID)
        assert mock_get.call_count == SUMMARY_CALL + BEYOND_APPEND_LIMIT
        urls = [call.args[0] for call in mock_get.call_args_list]
        assert urls[0].endswith(f"/tv/{SERIES_ID}")
        assert "append_to_response" not in mock_get.call_args_list[0].kwargs["params"]
        assert urls[1:] == [
            f"{tmdb.TMDB_BASE_URL}/tv/{SERIES_ID}/season/{n}"
            for n in range(1, BEYOND_APPEND_LIMIT + 1)
        ]
        assert [e.season for e in result.episodes] == list(range(1, BEYOND_APPEND_LIMIT + 1))


class TestMapping:
    def test_returns_contract_model(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        result = get_series_episodes(SERIES_ID)
        assert isinstance(result, SeriesEpisodesResponse)
        assert result.tmdb_id == SERIES_ID

    def test_specials_season_dropped_from_seasons_and_episodes(
        self, cache, mocker: MockerFixture
    ) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        result = get_series_episodes(SERIES_ID)
        assert [s.season for s in result.seasons] == [1, 2]
        assert all(e.season != SPECIALS_SEASON for e in result.episodes)

    def test_season_fields(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        first = get_series_episodes(SERIES_ID).seasons[0]
        assert first.season == 1
        assert first.name == "Season 1"
        assert first.episode_count == 2
        assert first.air_date == date(FIRST_YEAR, 1, 1)
        assert first.poster_path == "/season1.jpg"
        assert first.overview == "Season 1 overview."

    def test_episodes_flattened_in_season_episode_order(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        result = get_series_episodes(SERIES_ID)
        assert [(e.season, e.episode) for e in result.episodes] == [
            (1, 1),
            (1, 2),
            (2, 1),
            (2, 2),
        ]

    def test_episode_fields(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        first = get_series_episodes(SERIES_ID).episodes[0]
        assert first.title == "S1E1"
        assert first.air_date == date(FIRST_YEAR, 1, 1)
        assert first.overview == "Episode 1 of season 1."
        assert first.still_path == "/s1e1.jpg"
        assert first.runtime_minutes == 47

    def test_empty_air_date_becomes_none(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        unaired = get_series_episodes(SERIES_ID).episodes[2]
        assert (unaired.season, unaired.episode) == (2, 1)
        assert unaired.air_date is None

    def test_next_episode_mapped(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        next_episode = get_series_episodes(SERIES_ID).next_episode
        assert next_episode is not None
        assert (next_episode.season, next_episode.episode) == (3, 1)
        assert next_episode.air_date == date(2030, 1, 1)
        assert next_episode.still_path is None
        assert next_episode.runtime_minutes is None

    def test_no_next_episode_is_none(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, {**SERIES_PAYLOAD, "next_episode_to_air": None})
        assert get_series_episodes(SERIES_ID).next_episode is None

    def test_status_passed_through(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        assert get_series_episodes(SERIES_ID).status == "Returning Series"


class TestCaching:
    def test_second_call_does_not_hit_tmdb(self, cache, mocker: MockerFixture) -> None:
        mock_get = _mock_get(mocker, SERIES_PAYLOAD)
        first = get_series_episodes(SERIES_ID)
        second = get_series_episodes(SERIES_ID)
        assert mock_get.call_count == SMALL_SHOW_CALLS
        assert second == first

    def test_key_varies_by_series_and_language(self, cache, mocker: MockerFixture) -> None:
        mock_get = _mock_get(mocker, SERIES_PAYLOAD)
        get_series_episodes(SERIES_ID)
        get_series_episodes(SERIES_ID + 1)
        mocker.patch.object(tmdb.config, "target_language", "fr")
        get_series_episodes(SERIES_ID)
        assert mock_get.call_count == 3 * SMALL_SHOW_CALLS

    def test_ttl_read_from_runtime_setting_at_write_time(
        self, cache, mocker: MockerFixture
    ) -> None:
        _mock_get(mocker, SERIES_PAYLOAD)
        spy = mocker.spy(cache, "set")
        mocker.patch.object(tmdb.config, "discover_cache_seconds", 7200)
        get_series_episodes(SERIES_ID)
        assert spy.call_args.kwargs["expire"] == 7200

    def test_failure_is_not_cached(self, cache, mocker: MockerFixture) -> None:
        _mock_get(mocker, {}, status_code=500)
        with pytest.raises(TmdbUnavailableError):
            get_series_episodes(SERIES_ID)
        assert len(cache) == 0

    def test_delete_cache_route_clears_entries(
        self, cache, client: TestClient, mocker: MockerFixture
    ) -> None:
        mock_get = _mock_get(mocker, SERIES_PAYLOAD)
        get_series_episodes(SERIES_ID)
        assert client.delete("/api/v1/cache").status_code == 200
        get_series_episodes(SERIES_ID)
        assert mock_get.call_count == 2 * SMALL_SHOW_CALLS


class TestFailures:
    def test_missing_api_key_raises(self, cache, mocker: MockerFixture) -> None:
        mocker.patch.object(tmdb.config, "tmdb_api_key", None)
        mock_get = _mock_get(mocker, SERIES_PAYLOAD)
        with pytest.raises(TmdbUnavailableError):
            get_series_episodes(SERIES_ID)
        mock_get.assert_not_called()

    def test_network_error_raises(self, cache, mocker: MockerFixture) -> None:
        mocker.patch.object(tmdb.requests, "get", side_effect=requests.ConnectionError("down"))
        with pytest.raises(TmdbUnavailableError):
            get_series_episodes(SERIES_ID)


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_show_identity_names_and_countries(mocker: MockerFixture) -> None:
    payload = {
        "name": "Demon Slayer: Kimetsu no Yaiba",
        "original_name": "鬼滅の刃",
        "origin_country": ["JP"],
        "alternative_titles": {"results": [{"title": "Demon Slayer"}, {"title": None}]},
    }
    get = _mock_get(mocker, payload)
    identity = get_show_identity(85937)
    assert identity.names == ["Demon Slayer: Kimetsu no Yaiba", "鬼滅の刃", "Demon Slayer"]
    assert identity.countries == ["JP"]
    assert get_show_identity(85937) == identity
    assert get.call_count == 1


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_without_an_origin_the_countries_that_made_it_count(mocker: MockerFixture) -> None:
    _mock_get(
        mocker,
        {"name": "X", "origin_country": [], "production_countries": [{"iso_3166_1": "CZ"}]},
    )
    assert get_show_identity(5).countries == ["CZ"]


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_a_country_title_never_goes_by_its_bare_name(mocker: MockerFixture) -> None:
    payload = {
        "name": "Love Island USA",
        "original_name": "Love Island USA",
        "origin_country": ["US"],
        "alternative_titles": {"results": [{"title": "Love Island"}]},
    }
    _mock_get(mocker, payload)
    assert get_show_identity(90521).names == ["Love Island USA"]


@pytest.mark.usefixtures("cache", "tmdb_config")
@pytest.mark.parametrize(
    ("name", "others", "is_shared"),
    [
        ("Love Island", [(2, "Love Island"), (3, "Love Island USA")], True),
        ("Love Island USA", [(2, "Love Island")], True),
        ("Love Island", [(3, "Love Island Australia")], True),
        ("Love Island", [(1, "Love Island"), (4, "Love Island: Aftersun")], False),
        ("Botched", [], False),
    ],
)
def test_show_origin_tells_whether_the_name_is_shared(
    mocker: MockerFixture, name: str, others: list[tuple[int, str]], is_shared: bool
) -> None:
    def answer(path: str, params: dict[str, str]) -> dict[str, object]:
        if path == "search/tv":
            return {"results": [{"id": n, "name": other} for n, other in others]}
        return {"name": name, "origin_country": ["CZ"], "original_language": "cs"}

    mocker.patch.object(tmdb, "_country_names", return_value={})
    get = mocker.patch.object(tmdb, "_tmdb_get", side_effect=answer)
    origin = get_show_origin(1)
    assert (origin.countries, origin.original_language) == (["CZ"], "cs")
    assert origin.shares_name is is_shared
    assert get_show_origin(1) == origin
    assert get.call_count == 2


COUNTRIES = [
    {"iso_3166_1": "US", "english_name": "United States of America"},
    {"iso_3166_1": "GB", "english_name": "United Kingdom"},
    {"iso_3166_1": "CZ", "english_name": "Czech Republic"},
    {"iso_3166_1": "SK", "english_name": "Slovakia"},
]


def _show(show_id: int, name: str, *codes: str) -> dict[str, object]:
    return {"id": show_id, "name": name, "origin_country": list(codes)}


@pytest.mark.usefixtures("cache", "tmdb_config")
@pytest.mark.parametrize(
    ("name", "codes", "others", "country"),
    [
        ("Love Island", ["GB"], ["Love Island USA"], "UK"),
        ("Love Island", ["CZ", "SK"], ["Love Island"], "Czech Republic, Slovakia"),
        ("Love Island USA", ["US"], ["Love Island"], None),
        ("Love Island", ["GB", "XX"], ["Love Island"], None),
        ("Love Island", [], ["Love Island"], None),
        ("Botched", ["US"], [], None),
    ],
)
def test_show_origin_names_the_country_beside_a_shared_name(
    mocker: MockerFixture, name: str, codes: list[str], others: list[str], country: str | None
) -> None:
    def answer(path: str, params: dict[str, str]) -> object:
        if path == "configuration/countries":
            return COUNTRIES
        if path == "search/tv":
            return {"results": [{"id": n, "name": other} for n, other in enumerate(others, 2)]}
        return {"name": name, "origin_country": codes}

    mocker.patch.object(tmdb, "_tmdb_get", side_effect=answer)
    assert get_show_origin(1).country == country
    assert get_show_origin(1).country == country


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_only_shows_of_one_list_that_share_a_name_get_a_country(mocker: MockerFixture) -> None:
    mocker.patch.object(tmdb, "_tmdb_get", return_value=COUNTRIES)
    listed = [
        _show(1, "Love Island", "GB"),
        _show(2, "Love Island USA", "US"),
        _show(3, "Love Island", "CZ"),
        _show(4, "Botched", "US"),
        _show(4, "Botched", "US"),
        {"id": 5, "name": None},
        {"id": 6, "name": ""},
    ]
    assert tmdb.countries_of_shared_names(listed) == {1: "UK", 3: "Czech Republic"}


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_without_the_names_of_the_countries_only_the_short_ones_are_used(
    mocker: MockerFixture,
) -> None:
    get = mocker.patch.object(tmdb, "_tmdb_get", side_effect=TmdbUnavailableError("down"))
    codes = ("GB", "US", "CZ")
    listed = [_show(n, "The Office", code) for n, code in enumerate(codes, 1)]
    assert tmdb.countries_of_shared_names(listed) == {1: "UK", 2: "USA"}
    assert get.call_count == 1


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_names_of_countries_are_only_asked_for_when_a_name_is_shared(
    mocker: MockerFixture,
) -> None:
    get = mocker.patch.object(tmdb, "_tmdb_get")
    assert tmdb.countries_of_shared_names([_show(1, "Botched", "US")]) == {}
    get.assert_not_called()


@pytest.mark.usefixtures("cache", "tmdb_config")
def test_a_discover_list_names_the_countries(mocker: MockerFixture) -> None:
    def answer(path: str, params: dict[str, object]) -> object:
        if path == "configuration/countries":
            return COUNTRIES
        return {"results": [_show(1, "The Office", "GB"), _show(2, "The Office", "US")]}

    mocker.patch.object(tmdb, "_tmdb_get", side_effect=answer)
    trending = tmdb.get_discover(MediaType.SHOW).items
    recommended = tmdb.get_recommendations(MediaType.SHOW, 9).items
    assert [item.country for item in trending] == ["UK", "USA"]
    assert [item.country for item in recommended] == ["UK", "USA"]
    assert [item.country for item in tmdb.get_discover(MediaType.MOVIE).items] == [None, None]
