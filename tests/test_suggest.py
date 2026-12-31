"""Suggestions while typing: which names, in which order, from one TMDB call."""

from typing import Any

import pytest
from fastapi import status as fastapi_status
from medialab_contracts import SUGGESTIONS_MAX, MediaType, SuggestKind
from pytest_mock import MockerFixture

from torrent_downloader.services import suggest as service
from torrent_downloader.services.tmdb import TmdbUnavailableError

URL = "/api/v1/search/tmdb/suggest"


def _hit(tmdb_id: int, name: str, kind: str = "movie", popularity: float = 1.0) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "movie": {"title": name, "release_date": "1998-07-01"},
        "tv": {"name": name, "first_air_date": ""},
        "person": {"name": name, "profile_path": "/face.jpg"},
    }[kind]
    return {"id": tmdb_id, "media_type": kind, "popularity": popularity, **fields}


@pytest.fixture(autouse=True)
def cache(mocker: MockerFixture) -> dict[Any, Any]:
    store: dict[Any, Any] = {}
    mocker.patch.object(service.app_cache, "get", side_effect=store.get)
    mocker.patch.object(
        service.app_cache, "set", side_effect=lambda key, value, expire: store.update({key: value})
    )
    return store


def _tmdb(mocker: MockerFixture, *hits: dict[str, Any]) -> Any:
    return mocker.patch.object(service, "_tmdb_get", return_value={"results": list(hits)})


def test_names_that_begin_with_the_text_come_first_then_the_most_popular(
    mocker: MockerFixture,
) -> None:
    _tmdb(
        mocker,
        _hit(1, "Alarm", popularity=90),
        _hit(2, "Army of Thieves", popularity=5),
        _hit(3, "Armageddon", popularity=50),
        _hit(4, "The Army", "tv", popularity=20),
    )
    found = service.suggest("arm", SuggestKind.TITLES).suggestions
    assert [s.name for s in found] == ["Armageddon", "The Army", "Army of Thieves", "Alarm"]
    assert (found[0].media_type, found[0].year) == (MediaType.MOVIE, "1998")
    assert (found[1].media_type, found[1].year) == (MediaType.SHOW, None)


def test_people_and_nameless_hits_are_left_out_of_titles(mocker: MockerFixture) -> None:
    _tmdb(mocker, _hit(1, "Armie Hammer", "person"), _hit(2, ""), _hit(3, "Army"))
    assert [s.tmdb_id for s in service.suggest("arm", SuggestKind.TITLES).suggestions] == [3]


@pytest.mark.parametrize(
    ("kind", "path", "media_type"),
    [
        (SuggestKind.TITLES, "search/multi", MediaType.MOVIE),
        (SuggestKind.MOVIES, "search/movie", MediaType.MOVIE),
        (SuggestKind.SHOWS, "search/tv", MediaType.SHOW),
        (SuggestKind.PEOPLE, "search/person", None),
    ],
)
def test_each_kind_asks_its_own_search(
    mocker: MockerFixture, kind: SuggestKind, path: str, media_type: MediaType | None
) -> None:
    hit = _hit(1, "Army") | {"name": "Army"}
    if kind is not SuggestKind.TITLES:
        del hit["media_type"]  # TMDB says it only in the mixed search
    get = _tmdb(mocker, hit)
    [found] = service.suggest("arm", kind).suggestions
    assert get.call_args.args == (path, {"query": "arm"})
    assert found.media_type is media_type


def test_only_the_best_few_and_the_same_text_asks_once(mocker: MockerFixture) -> None:
    get = _tmdb(mocker, *(_hit(i, f"Army {i}") for i in range(20)))
    assert len(service.suggest("Army  of", SuggestKind.TITLES).suggestions) == SUGGESTIONS_MAX
    service.suggest(" army of ", SuggestKind.TITLES)
    assert get.call_count == 1
    service.suggest("army of", SuggestKind.MOVIES)
    assert get.call_count == 2  # noqa: PLR2004


def test_route(client: Any, mocker: MockerFixture) -> None:
    _tmdb(mocker, _hit(1, "Army"))
    body = client.get(URL, params={"query": "arm", "kind": "movies"}).json()
    assert body["suggestions"][0]["name"] == "Army"


@pytest.mark.parametrize("query", ["ar", "  a  ", "a" * 101])
def test_a_text_of_the_wrong_length_is_refused(
    client: Any, mocker: MockerFixture, query: str
) -> None:
    get = _tmdb(mocker)
    resp = client.get(URL, params={"query": query})
    assert resp.status_code == fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT
    get.assert_not_called()


def test_tmdb_down_is_503(client: Any, mocker: MockerFixture) -> None:
    mocker.patch.object(service, "_tmdb_get", side_effect=TmdbUnavailableError("down"))
    resp = client.get(URL, params={"query": "arm"})
    assert resp.status_code == fastapi_status.HTTP_503_SERVICE_UNAVAILABLE


def test_typing_does_not_use_up_the_limit_of_searching(client: Any, mocker: MockerFixture) -> None:
    _tmdb(mocker, _hit(1, "Army"))
    searches_allowed = 20
    for _ in range(searches_allowed + 5):
        assert client.get(URL, params={"query": "arm"}).status_code == fastapi_status.HTTP_200_OK


def test_shows_that_share_a_name_have_their_country(mocker: MockerFixture) -> None:
    named = mocker.patch.object(service, "countries_of_shared_names", return_value={1: "UK"})
    shows = [_hit(1, "Love Island", "tv"), _hit(2, "Love Island USA", "tv")]
    _tmdb(mocker, *shows, _hit(1, "Love Island"))
    found = service.suggest("love island", SuggestKind.TITLES).suggestions
    assert named.call_args.args[0] == shows
    assert {(s.media_type, s.tmdb_id): s.country for s in found} == {
        (MediaType.SHOW, 1): "UK",
        (MediaType.SHOW, 2): None,
        (MediaType.MOVIE, 1): None,
    }
