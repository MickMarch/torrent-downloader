"""Title detail, person and people search from TMDB (MickMarch/medialab#191).

Fixtures are real TMDB responses recorded on 2026-12-21 and trimmed.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import status as fastapi_status
from medialab_contracts import MediaType, ShowOrigin
from pytest_mock import MockerFixture

from torrent_downloader.services import people, tmdb
from torrent_downloader.services.tmdb import TmdbNotFoundError, TmdbUnavailableError

FIXTURES: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "tmdb_people.json").read_text(encoding="utf-8")
)
DUNE_ID = 693134
TED_LASSO_ID = 97546
TOM_HANKS_ID = 31
TALK_SHOWS = {"This Morning", "Inside the Actors Studio"}


@pytest.fixture(autouse=True)
def empty_cache(mocker: MockerFixture) -> dict[Any, Any]:
    store: dict[Any, Any] = {}
    mocker.patch.object(people.app_cache, "get", side_effect=lambda key: store.get(key))
    mocker.patch.object(
        people.app_cache, "set", side_effect=lambda key, value, expire: store.update({key: value})
    )
    return store


@pytest.fixture(autouse=True)
def origin(mocker: MockerFixture) -> Any:
    known = ShowOrigin(tmdb_id=TED_LASSO_ID)
    return mocker.patch.object(people, "get_show_origin", return_value=known)


def _tmdb(mocker: MockerFixture, payload: dict[str, Any]) -> Any:
    return mocker.patch.object(people, "_tmdb_get", return_value=copy.deepcopy(payload))


class TestMovie:
    def test_one_call_with_credits_appended(self, mocker: MockerFixture) -> None:
        get = _tmdb(mocker, FIXTURES["movie"])
        people.get_title_detail(MediaType.MOVIE, DUNE_ID)
        path, params = get.call_args.args
        assert path == f"movie/{DUNE_ID}"
        assert "credits" in params["append_to_response"]

    def test_maps_details(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        title = people.get_title_detail(MediaType.MOVIE, DUNE_ID)
        assert title.title == "Dune: Part Two"
        assert title.year == "2024"
        assert title.runtime_minutes == FIXTURES["movie"]["runtime"]
        assert title.genres and title.production_companies
        assert title.certification == "PG-13"

    def test_key_crew_in_role_order_with_director_first(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        title = people.get_title_detail(MediaType.MOVIE, DUNE_ID)
        assert title.key_crew[0].name == "Denis Villeneuve"
        assert title.key_crew[0].job.startswith("Director")
        assert "Screenplay" in title.key_crew[0].job
        ids = [member.person_id for member in title.key_crew]
        assert len(ids) == len(set(ids))

    def test_cast_in_billing_order(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        cast = people.get_title_detail(MediaType.MOVIE, DUNE_ID).cast
        assert [member.order for member in cast] == sorted(member.order for member in cast)
        assert cast[0].character


class TestCountry:
    @pytest.mark.parametrize("country", ["USA", None])
    def test_a_show_has_what_its_origin_says(
        self, mocker: MockerFixture, origin: Any, country: str | None
    ) -> None:
        get = _tmdb(mocker, FIXTURES["tv"])
        origin.return_value = ShowOrigin(tmdb_id=TED_LASSO_ID, country=country)
        assert people.get_title_detail(MediaType.SHOW, TED_LASSO_ID).country == country
        # Asked every time, so that it is not kept from when TMDB did not answer.
        people.get_title_detail(MediaType.SHOW, TED_LASSO_ID)
        assert (get.call_count, origin.call_count) == (1, 2)

    def test_the_title_is_shown_without_it_when_tmdb_does_not_answer(
        self, mocker: MockerFixture, origin: Any
    ) -> None:
        _tmdb(mocker, FIXTURES["tv"])
        origin.side_effect = TmdbUnavailableError("down")
        title = people.get_title_detail(MediaType.SHOW, TED_LASSO_ID)
        assert (title.title, title.country) == ("Ted Lasso", None)

    def test_a_movie_is_not_asked_about(self, mocker: MockerFixture, origin: Any) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        assert people.get_title_detail(MediaType.MOVIE, DUNE_ID).country is None
        origin.assert_not_called()


class TestShow:
    def test_one_call_with_aggregate_credits(self, mocker: MockerFixture) -> None:
        get = _tmdb(mocker, FIXTURES["tv"])
        people.get_title_detail(MediaType.SHOW, TED_LASSO_ID)
        path, params = get.call_args.args
        assert path == f"tv/{TED_LASSO_ID}"
        assert "aggregate_credits" in params["append_to_response"]

    def test_roles_joined_and_creators_first(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["tv"])
        title = people.get_title_detail(MediaType.SHOW, TED_LASSO_ID)
        assert title.cast[0].character == "Ted Lasso"
        assert title.cast[0].episode_count
        assert title.key_crew[0].job == "Creator"
        creators = [m.name for m in title.key_crew if m.job == "Creator"]
        assert "Bill Lawrence" in creators
        producer_ids = [m.person_id for m in title.key_crew if m.job == "Executive Producer"]
        creator_ids = {m.person_id for m in title.key_crew if m.job == "Creator"}
        assert len(producer_ids) == people.SHOW_EXECUTIVE_PRODUCERS_SHOWN
        assert not set(producer_ids) & creator_ids
        assert title.seasons and title.episodes
        assert title.networks


class TestImdbId:
    @pytest.mark.parametrize(
        ("media_type", "fixture"), [(MediaType.MOVIE, "movie"), (MediaType.SHOW, "tv")]
    )
    @pytest.mark.parametrize(
        ("external_ids", "imdb_id"),
        [
            ({"external_ids": {"imdb_id": "tt15239678"}}, "tt15239678"),
            ({"external_ids": {"imdb_id": ""}}, None),
            ({"external_ids": {"imdb_id": None}}, None),
            ({}, None),
        ],
    )
    def test_comes_with_the_title(
        self,
        mocker: MockerFixture,
        media_type: MediaType,
        fixture: str,
        external_ids: dict[str, Any],
        imdb_id: str | None,
    ) -> None:
        payload = {k: v for k, v in FIXTURES[fixture].items() if k != "external_ids"}
        get = _tmdb(mocker, {**payload, **external_ids})
        assert people.get_title_detail(media_type, DUNE_ID).imdb_id == imdb_id
        get.assert_called_once()
        assert "external_ids" in get.call_args.args[1]["append_to_response"].split(",")

    def test_a_title_stored_before_there_were_ids_is_read_again(
        self, mocker: MockerFixture, empty_cache: dict[Any, Any]
    ) -> None:
        _tmdb(mocker, {**FIXTURES["movie"], "external_ids": {"imdb_id": "tt1"}})
        people.get_title_detail(MediaType.MOVIE, DUNE_ID)
        ((key, stored),) = list(empty_cache.items())
        old_key = tuple("title" if part == people.CACHE_KIND_TITLE else part for part in key)
        empty_cache.clear()
        empty_cache[old_key] = {**stored, "imdb_id": None}
        assert people.get_title_detail(MediaType.MOVIE, DUNE_ID).imdb_id == "tt1"


class TestPerson:
    def test_one_call_with_combined_credits(self, mocker: MockerFixture) -> None:
        get = _tmdb(mocker, FIXTURES["person"])
        people.get_person_detail(TOM_HANKS_ID)
        path, params = get.call_args.args
        assert path == f"person/{TOM_HANKS_ID}"
        assert params["append_to_response"] == "combined_credits"

    def test_talk_and_news_appearances_are_dropped(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["person"])
        titles = {credit.title for credit in people.get_person_detail(TOM_HANKS_ID).credits}
        assert not titles & TALK_SHOWS
        assert {"Forrest Gump", "Family Ties"} <= titles

    def test_cast_and_crew_on_one_title_merge(self, mocker: MockerFixture) -> None:
        payload = copy.deepcopy(FIXTURES["person"])
        gump = next(
            c for c in payload["combined_credits"]["cast"] if c.get("title") == "Forrest Gump"
        )
        payload["combined_credits"]["crew"].append(
            {**gump, "job": "Producer", "department": "Production"}
        )
        _tmdb(mocker, payload)
        credits = people.get_person_detail(TOM_HANKS_ID).credits
        gumps = [c for c in credits if c.title == "Forrest Gump"]
        assert len(gumps) == 1
        assert "Forrest Gump" in gumps[0].roles and "Producer" in gumps[0].roles

    def test_two_jobs_on_one_show_merge(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["person"])
        credits = people.get_person_detail(TOM_HANKS_ID).credits
        moon = [c for c in credits if c.title == "From the Earth to the Moon"]
        assert len(moon) == 1
        assert moon[0].media_type is MediaType.SHOW
        assert "Director" in moon[0].roles and "Writer" in moon[0].roles

    def test_short_tv_acting_is_a_guest_credit(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["person"])
        credits = {c.title: c for c in people.get_person_detail(TOM_HANKS_ID).credits}
        assert credits["Life with Bonnie"].guest is True
        assert credits["Family Ties"].guest is False
        assert credits["Forrest Gump"].guest is False
        assert credits["From the Earth to the Moon"].guest is False

    def test_crew_work_makes_a_short_role_not_a_guest(self, mocker: MockerFixture) -> None:
        payload = copy.deepcopy(FIXTURES["person"])
        combined = payload["combined_credits"]
        bonnie = next(c for c in combined["cast"] if c.get("name") == "Life with Bonnie")
        combined["crew"].append({**bonnie, "job": "Director", "department": "Directing"})
        _tmdb(mocker, payload)
        credits = {c.title: c for c in people.get_person_detail(TOM_HANKS_ID).credits}
        assert credits["Life with Bonnie"].guest is False

    @pytest.mark.parametrize(
        ("parts", "guest"),
        [
            ([{"episode_count": 2}], True),
            ([{"episode_count": 3}], False),
            ([{}], False),
            ([{"episode_count": 2}, {"episode_count": 2}], False),
        ],
    )
    def test_guest_episode_rule(
        self, mocker: MockerFixture, parts: list[dict[str, Any]], guest: bool
    ) -> None:
        payload = copy.deepcopy(FIXTURES["person"])
        combined = payload["combined_credits"]
        bonnie = next(c for c in combined["cast"] if c.get("name") == "Life with Bonnie")
        combined["cast"].remove(bonnie)
        base = {k: v for k, v in bonnie.items() if k != "episode_count"}
        combined["cast"].extend({**base, **part} for part in parts)
        _tmdb(mocker, payload)
        credits = {c.title: c for c in people.get_person_detail(TOM_HANKS_ID).credits}
        assert credits["Life with Bonnie"].guest is guest

    def test_details(self, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["person"])
        person = people.get_person_detail(TOM_HANKS_ID)
        assert person.name == "Tom Hanks"
        assert person.known_for_department == "Acting"
        assert person.birthday


class TestPeopleSearch:
    def test_maps_hits_with_up_to_three_known_titles(self, mocker: MockerFixture) -> None:
        get = _tmdb(mocker, FIXTURES["search_person"])
        found = people.search_people("chris", 1)
        path, params = get.call_args.args
        assert path == "search/person"
        assert params["query"] == "chris"
        assert found.results[0].name == "Chris Hemsworth"
        assert all(len(hit.known_for) <= people.KNOWN_FOR_LIMIT for hit in found.results)
        assert found.total_results == FIXTURES["search_person"]["total_results"]


class TestCache:
    def test_second_read_is_served_from_cache(self, mocker: MockerFixture) -> None:
        get = _tmdb(mocker, FIXTURES["person"])
        people.get_person_detail(TOM_HANKS_ID)
        people.get_person_detail(TOM_HANKS_ID)
        assert get.call_count == 1

    def test_title_cache_key_includes_language(
        self, mocker: MockerFixture, empty_cache: dict[Any, Any]
    ) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        mocker.patch.object(people.config, "target_language", "fr")
        people.get_title_detail(MediaType.MOVIE, DUNE_ID)
        assert any("fr" in key for key in empty_cache)


class TestRoutes:
    def test_title_route(self, client: Any, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["movie"])
        resp = client.get(f"/api/v1/search/tmdb/movie/{DUNE_ID}/full")
        assert resp.status_code == fastapi_status.HTTP_200_OK
        assert resp.json()["title"] == "Dune: Part Two"

    def test_person_route(self, client: Any, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["person"])
        resp = client.get(f"/api/v1/search/tmdb/person/{TOM_HANKS_ID}")
        assert resp.status_code == fastapi_status.HTTP_200_OK
        assert resp.json()["name"] == "Tom Hanks"

    def test_people_route(self, client: Any, mocker: MockerFixture) -> None:
        _tmdb(mocker, FIXTURES["search_person"])
        resp = client.get("/api/v1/search/tmdb/people", params={"query": "chris"})
        assert resp.status_code == fastapi_status.HTTP_200_OK
        assert resp.json()["results"][0]["name"] == "Chris Hemsworth"

    def test_not_found_is_404(self, client: Any, mocker: MockerFixture) -> None:
        mocker.patch.object(people, "_tmdb_get", side_effect=TmdbNotFoundError("gone"))
        resp = client.get("/api/v1/search/tmdb/person/1")
        assert resp.status_code == fastapi_status.HTTP_404_NOT_FOUND

    def test_blank_people_query_is_422(self, client: Any) -> None:
        resp = client.get("/api/v1/search/tmdb/people", params={"query": "   "})
        assert resp.status_code == fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_tmdb_down_is_503(self, client: Any, mocker: MockerFixture) -> None:
        mocker.patch.object(people, "_tmdb_get", side_effect=TmdbUnavailableError("down"))
        resp = client.get(f"/api/v1/search/tmdb/movie/{DUNE_ID}/full")
        assert resp.status_code == fastapi_status.HTTP_503_SERVICE_UNAVAILABLE
        assert resp.json()["code"] == "TMDB_UNAVAILABLE"


def test_tmdb_get_raises_not_found_on_404(mocker: MockerFixture) -> None:
    from torrent_downloader.services import tmdb

    response = mocker.MagicMock(status_code=fastapi_status.HTTP_404_NOT_FOUND)
    mocker.patch.object(tmdb, "_get_or_unavailable", return_value=response)
    mocker.patch.object(tmdb.config, "tmdb_api_key", "k")
    with pytest.raises(TmdbNotFoundError):
        tmdb._tmdb_get("person/1", {})


def test_credits_on_two_shows_of_one_name_have_their_country(mocker: MockerFixture) -> None:
    def part(kind: str, tmdb_id: int, code: str) -> dict[str, Any]:
        credit = {"id": tmdb_id, "media_type": kind, "origin_country": [code], "episode_count": 9}
        return credit | {"name" if kind == "tv" else "title": "The Office"}

    mocker.patch.object(tmdb, "_country_names", return_value={"GB": "UK", "US": "USA"})
    cast = [part("tv", 1, "GB"), part("tv", 2, "US"), part("movie", 1, "GB")]
    credits = people._person_credits({"cast": cast})
    assert [credit.country for credit in credits] == ["UK", "USA", None]
