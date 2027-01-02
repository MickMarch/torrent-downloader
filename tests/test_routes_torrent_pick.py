"""HTTP layer tests for GET /api/v1/search/torrents/pick."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from medialab_contracts import MissReason
from pytest_mock import MockerFixture

from torrent_downloader.core.config import config
from torrent_downloader.core.constants import PickFallback
from torrent_downloader.core.errors import AppException, ErrorCode
from torrent_downloader.routers import search as search_module
from torrent_downloader.schemas.torrents import TorrentResult
from torrent_downloader.services.tmdb import ShowIdentity, TmdbUnavailableError

PICK_URL = "/api/v1/search/torrents/pick"
SEARCH_ROUTER = "torrent_downloader.routers.search"

EPISODE_PARAMS = {"query": "the wire", "season": 2, "episode": 5, "resolution": "1080p"}
MOVIE_PARAMS = {"query": "the godfather 1972", "media_type": "movie", "resolution": "1080p"}


def _make_torrent(name: str, seeders: int, url: str) -> dict[str, Any]:
    return {
        "fileName": name,
        "fileUrl": url,
        "nbSeeders": seeders,
        "nbLeechers": 5,
        "siteUrl": "https://example.com",
        "descrLink": "https://example.com/desc",
        "fileSize": 2_000_000_000,
    }


EXACT_1080 = _make_torrent("The.Wire.S02E05.1080p.WEB", 80, "magnet:?xt=urn:btih:aaa")
EXACT_720 = _make_torrent("The.Wire.S02E05.720p.WEB", 30, "magnet:?xt=urn:btih:bbb")
SEASON_PACK = _make_torrent("The.Wire.S02.1080p.BluRay", 900, "magnet:?xt=urn:btih:ccc")

MOVIE_1080 = _make_torrent("The.Godfather.1972.1080p.BluRay", 120, "magnet:?xt=urn:btih:ddd")

MOCK_RESULTS: list[dict[str, Any]] = [SEASON_PACK, EXACT_1080, EXACT_720]


def _patch_pipeline(mocker: MockerFixture, results: list[dict[str, Any]]) -> None:
    mocker.patch(f"{SEARCH_ROUTER}.get_torrent_client", return_value=mocker.MagicMock())
    mocker.patch(f"{SEARCH_ROUTER}.run_pattern_searches", return_value={})
    mocker.patch(f"{SEARCH_ROUTER}.search_torrents", return_value=results)
    mocker.patch(f"{SEARCH_ROUTER}.filter_and_sort_results", return_value=results)


@pytest.fixture
def unauthed_client() -> TestClient:
    from torrent_downloader.main import app

    return TestClient(app, raise_server_exceptions=False)


class TestPickRoute:
    def test_returns_one_torrent_result(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 200
        body = response.json()
        assert body["fileName"] == EXACT_1080["fileName"]
        assert body["fileUrl"] == EXACT_1080["fileUrl"]
        assert body["nbSeeders"] == EXACT_1080["nbSeeders"]
        assert "languages" in body
        assert "multiAudio" in body

    def test_falls_back_one_bucket_lower(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, [SEASON_PACK, EXACT_720])
        body = client.get(PICK_URL, params=EPISODE_PARAMS).json()
        assert body["fileName"] == EXACT_720["fileName"]

    def test_returns_404_no_candidate_when_nothing_qualifies(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [SEASON_PACK])
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_returns_404_no_candidate_when_search_is_empty(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [])
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_searches_the_episode_scope_as_a_show(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        spy = mocker.patch(f"{SEARCH_ROUTER}.filter_by_scope", return_value=MOCK_RESULTS)
        client.get(PICK_URL, params=EPISODE_PARAMS)
        scope_arg = spy.call_args.args[1]
        assert scope_arg.media_type.value == "show"
        assert scope_arg.season == 2
        assert scope_arg.episode == 5

    def test_alt_query_is_searched_too(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        search = mocker.patch(f"{SEARCH_ROUTER}.search_torrents", return_value=MOCK_RESULTS)
        client.get(PICK_URL, params={**EPISODE_PARAMS, "alt_query": "wire"})
        assert [c.args[1] for c in search.call_args_list] == ["the wire", "wire"]

    def test_returns_503_when_client_unavailable(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mocker.patch(f"{SEARCH_ROUTER}.get_torrent_client", return_value=None)
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 503
        assert response.json()["code"] == ErrorCode.QB_UNAVAILABLE.value


class TestPickValidation:
    def test_season_only_picks_the_pack(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        params = {k: v for k, v in EPISODE_PARAMS.items() if k != "episode"}
        response = client.get(PICK_URL, params=params)
        assert response.status_code == 200
        assert response.json()["fileName"] == SEASON_PACK["fileName"]

    def test_season_only_searches_the_season_scope(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        search = mocker.patch(f"{SEARCH_ROUTER}.search_torrents", return_value=MOCK_RESULTS)
        params = {k: v for k, v in EPISODE_PARAMS.items() if k != "episode"}
        client.get(PICK_URL, params=params)
        scope = search.call_args.args[2]
        assert (scope.season, scope.episode) == (2, None)

    def test_timeout_override_is_active_during_the_search_and_cleared_after(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        from torrent_downloader.services import qbittorrent as qb

        seen: list[int | None] = []

        def capture(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
            seen.append(qb.search_timeout_override.get())
            return MOCK_RESULTS

        _patch_pipeline(mocker, MOCK_RESULTS)
        mocker.patch(f"{SEARCH_ROUTER}.search_torrents", side_effect=capture)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "timeout_seconds": 90})
        assert response.status_code == 200
        assert seen and seen[0] == 90
        assert qb.search_timeout_override.get() is None

    def test_timeout_outside_the_setting_bounds_is_422(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        for value in (1, 10_000):
            response = client.get(PICK_URL, params={**EPISODE_PARAMS, "timeout_seconds": value})
            assert response.status_code == 422, value

    def test_missing_episode_is_422_for_a_movie_style_request(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        # Without a season there is no show scope at all.
        _patch_pipeline(mocker, MOCK_RESULTS)
        params = {k: v for k, v in EPISODE_PARAMS.items() if k not in ("episode", "season")}
        assert client.get(PICK_URL, params=params).status_code == 422

    def test_missing_season_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        params = {k: v for k, v in EPISODE_PARAMS.items() if k != "season"}
        assert client.get(PICK_URL, params=params).status_code == 422

    def test_missing_resolution_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        params = {k: v for k, v in EPISODE_PARAMS.items() if k != "resolution"}
        assert client.get(PICK_URL, params=params).status_code == 422

    def test_other_resolution_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "resolution": "Other"})
        assert response.status_code == 422
        assert response.json()["code"] == ErrorCode.INVALID_INPUT.value

    def test_unknown_resolution_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "resolution": "8K"})
        assert response.status_code == 422

    def test_zero_season_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "season": 0})
        assert response.status_code == 422
        assert response.json()["code"] == ErrorCode.INVALID_INPUT.value

    def test_negative_min_seeders_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "min_seeders": -1})
        assert response.status_code == 422


class TestPickMovieScope:
    def test_movie_picks_a_movie_release(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, [SEASON_PACK, MOVIE_1080])
        mocker.patch(f"{SEARCH_ROUTER}._movie_bare_title_pass", return_value=[])
        response = client.get(PICK_URL, params=MOVIE_PARAMS)
        assert response.status_code == 200
        assert response.json()["fileName"] == MOVIE_1080["fileName"]

    def test_movie_searches_the_movie_scope(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [MOVIE_1080])
        mocker.patch(f"{SEARCH_ROUTER}._movie_bare_title_pass", return_value=[])
        search = mocker.patch(f"{SEARCH_ROUTER}.search_torrents", return_value=[MOVIE_1080])
        client.get(PICK_URL, params=MOVIE_PARAMS)
        scope = search.call_args.args[2]
        assert (scope.media_type.value, scope.season, scope.episode) == ("movie", None, None)

    def test_movie_cam_is_never_picked(self, client: TestClient, mocker: MockerFixture) -> None:
        cam = _make_torrent("The.Godfather.1972.HDCAM.1080p", 900, "magnet:?xt=urn:btih:eee")
        _patch_pipeline(mocker, [cam])
        mocker.patch(f"{SEARCH_ROUTER}._movie_bare_title_pass", return_value=[])
        response = client.get(PICK_URL, params=MOVIE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_movie_with_a_season_is_422(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, [MOVIE_1080])
        response = client.get(PICK_URL, params={**MOVIE_PARAMS, "season": 1})
        assert response.status_code == 422
        assert response.json()["code"] == ErrorCode.INVALID_INPUT.value

    def test_movie_with_no_candidate_is_404(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [SEASON_PACK])
        mocker.patch(f"{SEARCH_ROUTER}._movie_bare_title_pass", return_value=[])
        response = client.get(PICK_URL, params=MOVIE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value


class TestPickSeederFloor:
    def test_explicit_min_seeders_is_applied(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "min_seeders": 81})
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_min_seeders_defaults_to_config(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        mocker.patch.object(config, "minimum_seeders", 81)
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_config_floor_at_result_seeders_keeps_it(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        mocker.patch.object(config, "minimum_seeders", EXACT_1080["nbSeeders"])
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 200
        assert response.json()["fileName"] == EXACT_1080["fileName"]


class TestPickAuth:
    def test_missing_key_is_403(self, unauthed_client: TestClient) -> None:
        response = unauthed_client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 403
        assert response.json()["code"] == ErrorCode.UNAUTHORIZED.value


class TestPickFallbackSetting:
    def test_none_returns_404_when_only_a_lower_bucket_qualifies(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [SEASON_PACK, EXACT_720])
        mocker.patch.object(config, "pick_resolution_fallback", PickFallback.NONE)
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 404
        assert response.json()["code"] == ErrorCode.NO_CANDIDATE.value

    def test_none_keeps_the_requested_bucket(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        mocker.patch.object(config, "pick_resolution_fallback", PickFallback.NONE)
        body = client.get(PICK_URL, params=EPISODE_PARAMS).json()
        assert body["fileName"] == EXACT_1080["fileName"]


FANSUB = _make_torrent(
    "[SubsPlease] Jujutsu Kaisen - 48 (1080p) [8BC8D419].mkv", 300, "magnet:?xt=urn:btih:eee"
)
DUAL = {**_make_torrent("The.Wire.S02E05.1080p.Dual.Audio", 20, "magnet:?xt=urn:btih:fff")}


class TestPickNumbering:
    def test_absolute_parameter_admits_fansub_names(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [FANSUB])
        params = {"query": "jujutsu kaisen", "season": 3, "episode": 1, "resolution": "1080p"}
        assert client.get(PICK_URL, params=params).status_code == 404
        body = client.get(PICK_URL, params={**params, "absolute": 48}).json()
        assert body["fileName"] == FANSUB["fileName"]

    def test_prefer_multi_audio_parameter(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, [EXACT_1080, DUAL])
        body = client.get(PICK_URL, params={**EPISODE_PARAMS, "prefer_multi_audio": True}).json()
        assert body["fileName"] == DUAL["fileName"]


class TestMoviePickForNobodyWatching:
    """What Auto-download and the one-tap button send."""

    PARAMS = {**MOVIE_PARAMS, "title": "The Godfather", "year": 1972}

    def _names(self, client: TestClient, mocker: MockerFixture, *names: str, **params) -> Any:
        found = [_make_torrent(n, 100 - i, f"magnet:?xt={i}") for i, n in enumerate(names)]
        _patch_pipeline(mocker, found)
        response = client.get(PICK_URL, params={**self.PARAMS, **params})
        return response.json().get("fileName")

    def test_another_title_and_a_name_without_a_year_are_refused(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        right = "The.Godfather.1972.1080p.BluRay"
        wrong = ["The.Godfather.Part.II.1974.1080p.BluRay", "The.Godfather.1080p.BluRay"]
        assert self._names(client, mocker, *wrong, right) == right
        assert self._names(client, mocker, *wrong) is None

    def test_quality(self, client: TestClient, mocker: MockerFixture) -> None:
        cam, web = "The.Godfather.1972.1080p.HDCAM", "The.Godfather.1972.1080p.WEB-DL"
        assert self._names(client, mocker, cam, web) == web
        assert self._names(client, mocker, web, cam, quality="capture") == cam

    @pytest.mark.parametrize("setting", list(PickFallback))
    def test_the_caller_decides_about_a_lower_resolution(
        self, client: TestClient, mocker: MockerFixture, setting: PickFallback
    ) -> None:
        mocker.patch.object(config, "pick_resolution_fallback", setting)
        low = "The.Godfather.1972.720p.BluRay"
        assert self._names(client, mocker, low, fallback=False) is None
        assert self._names(client, mocker, low, fallback=True) == low

    def test_says_the_resolution(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, [MOVIE_1080])
        assert client.get(PICK_URL, params=self.PARAMS).json()["resolution"] == "1080p"

    def test_leaves_out_what_failed_before(self, client: TestClient, mocker: MockerFixture) -> None:
        _patch_pipeline(mocker, MOCK_RESULTS)
        params = {**EPISODE_PARAMS, "exclude": [EXACT_1080["fileName"], "other"]}
        assert client.get(PICK_URL, params=params).json()["fileName"] == EXACT_720["fileName"]


AIRED = date(2026, 9, 7)
CZECH_PARAMS = {
    "query": "Love Island",
    "title": "Love Island",
    "year": 2021,
    "tmdb_id": 134156,
    "season": 6,
    "episode": 1,
    "resolution": "1080p",
    "min_seeders": 1,
}
USA_PARAMS = {**CZECH_PARAMS, "query": "Love Island USA", "title": "Love Island USA", "year": 2019}


ODD_DATES = {None: -1, "milliseconds": 1_767_139_200_000, "text": "last week"}


def _uploaded(name: str, day: Any) -> dict[str, Any]:
    seconds: Any = ODD_DATES.get(day)
    if isinstance(day, date):
        seconds = int(datetime.combine(day, time(), UTC).timestamp())
    return _make_torrent(name, 50, f"magnet:?xt=urn:btih:{name}") | {"pubDate": seconds}


class TestTheRightShow:
    @pytest.fixture(autouse=True)
    def _identity(self, mocker: MockerFixture) -> Any:
        return mocker.patch(
            f"{SEARCH_ROUTER}.get_show_identity",
            return_value=ShowIdentity(names=["Love Island"], countries=["CZ", "SK"]),
        )

    def test_a_show_of_another_country_is_refused(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        _patch_pipeline(mocker, [_uploaded("Love Island US S06E01 1080p", None)])
        assert client.get(PICK_URL, params=CZECH_PARAMS).status_code == 404

    @pytest.mark.parametrize(
        ("day", "status"),
        [
            (AIRED - timedelta(days=250), 404),
            (AIRED - timedelta(days=3), 404),
            (AIRED - timedelta(days=2), 200),
            (AIRED + timedelta(days=100), 200),
            (None, 200),
            ("milliseconds", 200),
            ("text", 200),
        ],
    )
    def test_an_upload_from_before_it_aired_is_refused(
        self, client: TestClient, mocker: MockerFixture, day: Any, status: int
    ) -> None:
        _patch_pipeline(mocker, [_uploaded("Love Island S06E01 1080p", day)])
        params = {**CZECH_PARAMS, "aired": AIRED.isoformat()}
        assert client.get(PICK_URL, params=params).status_code == status

    def test_another_name_of_the_show_will_do(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mocker.patch(
            f"{SEARCH_ROUTER}.get_show_identity",
            return_value=ShowIdentity(names=["Demon Slayer"], countries=["JP"]),
        )
        _patch_pipeline(mocker, [_uploaded("Demon Slayer S06E01 1080p", None)])
        params = {**CZECH_PARAMS, "title": "Demon Slayer: Kimetsu no Yaiba"}
        assert client.get(PICK_URL, params=params).status_code == 200

    def test_a_country_in_the_title_is_also_searched_short(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mocker.patch(
            f"{SEARCH_ROUTER}.get_show_identity",
            return_value=ShowIdentity(names=["Love Island USA"], countries=["US"]),
        )
        _patch_pipeline(mocker, [_uploaded("Love Island US S06E01 1080p", None)])
        searched = mocker.spy(search_module, "_search_grouped")
        assert client.get(PICK_URL, params=USA_PARAMS).status_code == 200
        assert [call.args[0] for call in searched.call_args_list] == ["Love Island USA"]

        mocker.patch.object(search_module, "_search_grouped", side_effect=[{}, {}]).reset_mock()
        assert client.get(PICK_URL, params=USA_PARAMS).status_code == 404
        queries = [call.args[0] for call in search_module._search_grouped.call_args_list]  # type: ignore[attr-defined]
        assert queries == ["Love Island USA", "Love Island US"]

    @pytest.mark.parametrize(("short_seeders", "taken"), [(50, 50), (3, 2), (None, 2)])
    def test_few_sharers_do_not_hide_a_better_copy_under_the_short_title(
        self, client: TestClient, mocker: MockerFixture, short_seeders: int | None, taken: int
    ) -> None:
        mocker.patch(
            f"{SEARCH_ROUTER}.get_show_identity",
            return_value=ShowIdentity(names=["Love Island USA"], countries=["US"]),
        )

        def found(seeders: int) -> dict:
            result = TorrentResult.model_validate(
                _uploaded("Love Island US S06E01 1080p", None) | {"nbSeeders": seeders}
            )
            return {"1080p": [result]}

        away = AppException(503, ErrorCode.INTERNAL_ERROR, "away")
        second = away if short_seeders is None else found(short_seeders)
        mocker.patch.object(search_module, "_search_grouped", side_effect=[found(2), second])
        params = {**USA_PARAMS, "any_seeders": True}
        assert client.get(PICK_URL, params=params).json()["nbSeeders"] == taken

    def test_without_an_answer_from_tmdb_nothing_is_picked(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mocker.patch(f"{SEARCH_ROUTER}.get_show_identity", side_effect=TmdbUnavailableError("down"))
        _patch_pipeline(mocker, [_uploaded("Love Island S06E01 1080p", None)])
        assert client.get(PICK_URL, params=CZECH_PARAMS).status_code == 503


class TestTheWholeSeries:
    PARAMS = {
        "query": "the wire",
        "resolution": "1080p",
        "whole_series_of": 5,
        "title": "The Wire",
        "year": 2002,
    }

    @pytest.mark.parametrize(
        ("name", "status"),
        [
            ("The Wire S01-S05 1080p BluRay", 200),
            ("The Wire (2002) Season 1-5 S01-S05 (1080p BluRay x265)", 200),
            ("The Wire Complete Series 1080p", 200),
            ("The Wire S01-S03 1080p", 404),
            ("The Wire S01-S06 1080p", 404),
            ("The Wire S01 1080p", 404),
            ("The Wire S01E01 1080p", 404),
            ("The Wire 1080p", 404),
            ("The Wire Tapping S01-S05 1080p", 404),
        ],
    )
    def test_takes_every_season_or_nothing(
        self, client: TestClient, mocker: MockerFixture, name: str, status: int
    ) -> None:
        _patch_pipeline(mocker, [_make_torrent(name, 900, "magnet:?xt=urn:btih:eee")])
        assert client.get(PICK_URL, params=self.PARAMS).status_code == status

    @pytest.mark.parametrize("more", [{"season": 1}, {"media_type": "movie"}])
    def test_is_a_show_without_a_season(self, client: TestClient, more: dict[str, Any]) -> None:
        assert client.get(PICK_URL, params=self.PARAMS | more).status_code == 422


class TestWhyNothing:
    RARE = _make_torrent("The.Wire.S02E05.1080p.WEB", 2, "magnet:?xt=urn:btih:eee")
    LOW = _make_torrent("The.Wire.S02E05.480p.WEB", 90, "magnet:?xt=urn:btih:fff")

    def _search(self, mocker: MockerFixture, *found: list[dict[str, Any]]) -> None:
        mocker.patch(f"{SEARCH_ROUTER}.get_torrent_client", return_value=mocker.MagicMock())
        mocker.patch(f"{SEARCH_ROUTER}.run_pattern_searches", return_value={})
        mocker.patch(f"{SEARCH_ROUTER}.search_torrents", side_effect=found)

    def test_a_copy_below_the_configured_minimum_is_a_reason(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        self._search(mocker, [self.RARE, self.LOW])
        response = client.get(PICK_URL, params=EPISODE_PARAMS)
        assert response.status_code == 404
        assert response.json()["reason"] == MissReason.FEW_SHARERS.value

    def test_a_request_cannot_go_below_the_configured_minimum(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        self._search(mocker, [self.RARE])
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "min_seeders": 1})
        assert response.status_code == 404

    def test_the_nearest_miss_of_both_searches(
        self, client: TestClient, mocker: MockerFixture
    ) -> None:
        mocker.patch(f"{SEARCH_ROUTER}.short_country_title", return_value="wire")
        self._search(mocker, [self.RARE], [])
        response = client.get(PICK_URL, params={**EPISODE_PARAMS, "title": "The Wire"})
        assert response.json()["reason"] == MissReason.FEW_SHARERS.value


def test_few_sharers_and_lower_quality_only_on_request(
    client: TestClient, mocker: MockerFixture
) -> None:
    few = {**EXACT_720, "nbSeeders": 1}
    _patch_pipeline(mocker, [few])
    assert client.get(PICK_URL, params=EPISODE_PARAMS).status_code == 404
    taken = client.get(PICK_URL, params={**EPISODE_PARAMS, "any_seeders": True})
    assert taken.json()["fileName"] == few["fileName"]
    unnamed = {**EXACT_720, "fileName": EXACT_720["fileName"].replace("720p", "480p")}
    _patch_pipeline(mocker, [unnamed])
    assert client.get(PICK_URL, params=EPISODE_PARAMS).status_code == 404
    taken = client.get(PICK_URL, params={**EPISODE_PARAMS, "lower_quality": True})
    assert taken.json()["fileName"] == unnamed["fileName"]
