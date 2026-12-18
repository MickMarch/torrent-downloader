"""A category search must not skip plugins that lack the category: qBittorrent
drops them, so they search ``all`` instead (MickMarch/medialab#182)."""

import threading
from typing import Any

import pytest
from pytest_mock import MockerFixture

from torrent_downloader.services import qbittorrent as qb


def plugin(name: str, categories: list[str], enabled: bool = True) -> dict[str, Any]:
    return {
        "name": name,
        "enabled": enabled,
        "supportedCategories": [{"id": c, "name": c.title()} for c in categories],
    }


PLUGINS = [
    plugin("limetorrents", ["all", "movies", "tv"]),
    plugin("eztv", ["all", "tv"]),
    plugin("piratebay", ["all", "movies"]),
    plugin("torrentscsv", ["all"]),
    plugin("disabled", ["all", "tv"], enabled=False),
]


class TestPluginGroups:
    def test_tv_goes_to_plugins_that_support_it_and_all_to_the_rest(self) -> None:
        assert qb.plugin_groups(PLUGINS, "tv") == [
            (["limetorrents", "eztv"], "tv"),
            (["piratebay", "torrentscsv"], "all"),
        ]

    def test_movies_groups_by_movie_support(self) -> None:
        assert qb.plugin_groups(PLUGINS, "movies") == [
            (["limetorrents", "piratebay"], "movies"),
            (["eztv", "torrentscsv"], "all"),
        ]

    def test_all_is_one_group(self) -> None:
        assert qb.plugin_groups(PLUGINS, "all") == [
            (["limetorrents", "eztv", "piratebay", "torrentscsv"], "all"),
        ]

    def test_disabled_plugins_are_left_out(self) -> None:
        names = [n for group, _ in qb.plugin_groups(PLUGINS, "tv") for n in group]
        assert "disabled" not in names

    def test_no_plugin_list_falls_back_to_every_plugin(self) -> None:
        assert qb.plugin_groups([], "tv") == [(["all"], "tv")]

    def test_categories_given_as_plain_strings_are_understood(self) -> None:
        plugins = [{"name": "old", "enabled": True, "supportedCategories": ["all", "tv"]}]
        assert qb.plugin_groups(plugins, "tv") == [(["old"], "tv")]


class TestSearchRunsEveryGroup:
    def test_results_from_both_groups_are_returned(self, mocker: MockerFixture) -> None:
        mocker.patch.object(qb.time, "sleep")
        client = mocker.MagicMock()
        client.search_plugins.return_value = PLUGINS
        client.search_start.side_effect = [{"id": 1}, {"id": 2}]
        client.search_status.return_value = [{"status": "Stopped", "total": 1}]
        client.search_results.side_effect = lambda search_id, limit: {
            "results": [{"fileUrl": f"from-{search_id}"}]
        }

        found = qb.execute_plugin_search(client, "Ted Lasso", "tv", timeout_seconds=10)

        starts = [call.kwargs for call in client.search_start.call_args_list]
        assert starts == [
            {"pattern": "Ted Lasso", "plugins": ["limetorrents", "eztv"], "category": "tv"},
            {"pattern": "Ted Lasso", "plugins": ["piratebay", "torrentscsv"], "category": "all"},
        ]
        assert sorted(r["fileUrl"] for r in found) == ["from-1", "from-2"]
        assert sorted(c.kwargs["search_id"] for c in client.search_delete.call_args_list) == [1, 2]

    def test_a_list_like_plugin_collection_is_used(self, mocker: MockerFixture) -> None:
        """qbittorrent-api returns its own collection type, not a list."""

        class PluginList(tuple):
            pass

        mocker.patch.object(qb.time, "sleep")
        client = mocker.MagicMock()
        client.search_plugins.return_value = PluginList(PLUGINS)
        client.search_start.side_effect = [{"id": 1}, {"id": 2}]
        client.search_status.return_value = [{"status": "Stopped", "total": 0}]
        client.search_results.return_value = {"results": []}

        qb.execute_plugin_search(client, "Ted Lasso", "tv", timeout_seconds=10)

        assert client.search_start.call_count == 2

    def test_timeout_stops_every_group_still_running(self, mocker: MockerFixture) -> None:
        mocker.patch.object(qb.time, "sleep")
        times = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
        mocker.patch.object(qb.time, "time", side_effect=lambda: next(times))
        client = mocker.MagicMock()
        client.search_plugins.return_value = PLUGINS
        client.search_start.side_effect = [{"id": 1}, {"id": 2}]
        client.search_status.return_value = [{"status": "Running", "total": 0}]
        client.search_results.return_value = {"results": []}

        qb.execute_plugin_search(client, "Slow", "tv", timeout_seconds=5)

        assert sorted(c.kwargs["search_id"] for c in client.search_stop.call_args_list) == [1, 2]


class TestConcurrentSearchCap:
    """qBittorrent refuses a sixth running search (409)."""

    def test_two_groups_halve_the_pattern_workers(self) -> None:
        assert qb.pattern_workers(pending=6, groups=2, concurrency=4) == 2

    def test_one_group_keeps_the_configured_concurrency(self) -> None:
        assert qb.pattern_workers(pending=6, groups=1, concurrency=4) == 4

    def test_never_more_workers_than_patterns(self) -> None:
        assert qb.pattern_workers(pending=1, groups=1, concurrency=4) == 1

    def test_always_at_least_one_worker(self) -> None:
        assert qb.pattern_workers(pending=3, groups=9, concurrency=4) == 1

    def test_jobs_in_flight_stay_within_the_qbittorrent_limit(self) -> None:
        for groups in (1, 2):
            for concurrency in range(1, 9):
                workers = qb.pattern_workers(pending=8, groups=groups, concurrency=concurrency)
                assert workers * groups <= qb.QB_MAX_CONCURRENT_SEARCHES


class TestCleanup:
    def test_a_failed_second_start_still_deletes_the_first_job(self, mocker: MockerFixture) -> None:
        client = mocker.MagicMock()
        client.search_plugins.return_value = PLUGINS
        client.search_start.side_effect = [{"id": 1}, RuntimeError("409")]

        with pytest.raises(RuntimeError):
            qb.execute_plugin_search(client, "Ted Lasso", "tv", timeout_seconds=10)

        assert [c.kwargs["search_id"] for c in client.search_delete.call_args_list] == [1]

    def test_a_failed_delete_keeps_the_results_and_deletes_the_rest(
        self, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(qb.time, "sleep")
        client = mocker.MagicMock()
        client.search_plugins.return_value = PLUGINS
        client.search_start.side_effect = [{"id": 1}, {"id": 2}]
        client.search_status.return_value = [{"status": "Stopped", "total": 1}]
        client.search_results.side_effect = lambda search_id, limit: {
            "results": [{"fileUrl": f"from-{search_id}"}]
        }
        client.search_delete.side_effect = [RuntimeError("gone"), None]

        found = qb.execute_plugin_search(client, "Ted Lasso", "tv", timeout_seconds=10)

        assert len(found) == 2
        assert client.search_delete.call_count == 2


class TestSearchSlots:
    def test_a_claim_waits_until_enough_slots_are_free(self) -> None:
        slots = qb.SearchSlots(capacity=2)
        got = threading.Event()
        with slots.claim(1):

            def second() -> None:
                with slots.claim(2):
                    got.set()

            worker = threading.Thread(target=second)
            worker.start()
            assert not got.wait(timeout=0.1)
        worker.join(timeout=1)
        assert got.is_set()

    def test_a_claim_larger_than_capacity_takes_the_whole_pool(self) -> None:
        slots = qb.SearchSlots(capacity=2)
        with slots.claim(3):
            pass
        with slots.claim(2):
            pass


class TestPluginListReadOnce:
    def test_every_pattern_shares_one_plugin_read(self, mocker: MockerFixture) -> None:
        mocker.patch.object(qb.time, "sleep")
        mocker.patch.object(qb.app_cache, "get", return_value=None)
        mocker.patch.object(qb.app_cache, "set")
        client = mocker.MagicMock()
        client.search_plugins.return_value = PLUGINS
        ids = iter(range(1, 100))
        client.search_start.side_effect = lambda **_: {"id": next(ids)}
        client.search_status.return_value = [{"status": "Stopped", "total": 0}]
        client.search_results.return_value = {"results": []}

        qb.run_pattern_searches(client, ["a", "b", "c"], "tv")

        assert client.search_plugins.call_count == 1
