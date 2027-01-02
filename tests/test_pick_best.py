"""Unit tests for the automatic pick rule over grouped search results."""

from typing import Any

import pytest
from medialab_contracts import PICK_RESOLUTIONS, MissReason, ReleaseQuality

from torrent_downloader.schemas.torrents import TorrentResult
from torrent_downloader.services.qbittorrent import (
    PICK_RESOLUTION_ORDER,
    RES_GROUP_4K,
    RES_GROUP_720,
    RES_GROUP_1080,
    RES_GROUP_OTHER,
    is_exact_season_pack,
    is_movie_release,
    is_pre_release,
)
from torrent_downloader.services.qbittorrent import pick_best as pick_or_reason

SEASON = 2
EPISODE = 5
NO_FLOOR = 0
HIGH_FLOOR = 100


def pick_best(grouped: dict[str, list[TorrentResult]], **kwargs: Any) -> TorrentResult | None:
    picked = pick_or_reason(grouped, **kwargs)
    return None if isinstance(picked, MissReason) else picked


def _result(name: str, seeders: int = 50, size: int = 1_000_000_000) -> TorrentResult:
    return TorrentResult(
        fileName=name,
        fileUrl=f"magnet:?xt=urn:btih:{abs(hash((name, seeders, size))):x}",
        nbSeeders=seeders,
        nbLeechers=1,
        siteUrl="https://example.com",
        descrLink="https://example.com/desc",
        fileSize=size,
    )


def _pick(
    grouped: dict[str, list[TorrentResult]],
    resolution: str = RES_GROUP_1080,
    min_seeders: int = NO_FLOOR,
    episode: int | None = EPISODE,
    fallback: bool = True,
) -> TorrentResult | None:
    return pick_best(
        grouped,
        season=SEASON,
        episode=episode,
        resolution=resolution,
        min_seeders=min_seeders,
        fallback=fallback,
    )


class TestBucketOrder:
    def test_order_is_highest_to_lowest_without_other(self) -> None:
        assert PICK_RESOLUTION_ORDER == (RES_GROUP_4K, RES_GROUP_1080, RES_GROUP_720)
        assert RES_GROUP_OTHER not in PICK_RESOLUTION_ORDER


class TestEpisodeScope:
    def test_season_pack_is_never_picked(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S02.1080p.BluRay", seeders=900)]}
        assert _pick(grouped) is None

    def test_complete_series_pack_is_never_picked(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.Complete.Series.1080p", seeders=900)]}
        assert _pick(grouped) is None

    def test_other_episode_in_same_season_is_never_picked(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S02E04.1080p.WEB", seeders=900)]}
        assert _pick(grouped) is None

    def test_same_episode_number_in_another_season_is_never_picked(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S03E05.1080p.WEB", seeders=900)]}
        assert _pick(grouped) is None

    def test_exact_episode_beats_a_better_seeded_pack(self) -> None:
        exact = _result("The.Wire.S02E05.1080p.WEB", seeders=20)
        grouped = {RES_GROUP_1080: [_result("The.Wire.S02.1080p.BluRay", seeders=900), exact]}
        assert _pick(grouped) == exact


class TestSeederFloor:
    def test_below_floor_is_dropped(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S02E05.1080p.WEB", seeders=49)]}
        assert _pick(grouped, min_seeders=50) is None

    def test_at_floor_is_kept(self) -> None:
        exact = _result("The.Wire.S02E05.1080p.WEB", seeders=50)
        assert _pick({RES_GROUP_1080: [exact]}, min_seeders=50) == exact

    def test_floor_applies_to_the_fallback_bucket_too(self) -> None:
        grouped = {RES_GROUP_720: [_result("The.Wire.S02E05.720p.WEB", seeders=10)]}
        assert _pick(grouped, resolution=RES_GROUP_1080, min_seeders=50) is None


class TestResolutionBucket:
    def test_exact_bucket_wins_over_a_better_seeded_lower_bucket(self) -> None:
        exact = _result("The.Wire.S02E05.1080p.WEB", seeders=10)
        grouped = {
            RES_GROUP_1080: [exact],
            RES_GROUP_720: [_result("The.Wire.S02E05.720p.WEB", seeders=500)],
        }
        assert _pick(grouped, resolution=RES_GROUP_1080) == exact

    def test_higher_bucket_is_never_picked(self) -> None:
        grouped = {RES_GROUP_4K: [_result("The.Wire.S02E05.2160p.WEB", seeders=500)]}
        assert _pick(grouped, resolution=RES_GROUP_1080) is None

    def test_falls_back_one_bucket_lower_when_exact_is_empty(self) -> None:
        lower = _result("The.Wire.S02E05.720p.WEB", seeders=30)
        assert _pick({RES_GROUP_720: [lower]}, resolution=RES_GROUP_1080) == lower

    def test_falls_back_two_buckets_when_both_above_are_empty(self) -> None:
        lower = _result("The.Wire.S02E05.720p.WEB", seeders=30)
        assert _pick({RES_GROUP_720: [lower]}, resolution=RES_GROUP_4K) == lower

    def test_falls_back_when_exact_bucket_has_only_packs(self) -> None:
        lower = _result("The.Wire.S02E05.720p.WEB", seeders=30)
        grouped = {
            RES_GROUP_1080: [_result("The.Wire.S02.1080p.BluRay", seeders=900)],
            RES_GROUP_720: [lower],
        }
        assert _pick(grouped, resolution=RES_GROUP_1080) == lower

    def test_never_falls_back_to_other(self) -> None:
        grouped = {RES_GROUP_OTHER: [_result("The.Wire.S02E05.HDTV.x264", seeders=900)]}
        assert _pick(grouped, resolution=RES_GROUP_720) is None


class TestTieBreak:
    def test_highest_seeders_wins(self) -> None:
        best = _result("The.Wire.S02E05.1080p.WEB-B", seeders=80)
        grouped = {
            RES_GROUP_1080: [
                _result("The.Wire.S02E05.1080p.WEB-A", seeders=40),
                best,
                _result("The.Wire.S02E05.1080p.WEB-C", seeders=60),
            ]
        }
        assert _pick(grouped) == best

    def test_equal_seeders_prefers_the_larger_file(self) -> None:
        larger = _result("The.Wire.S02E05.1080p.WEB-B", seeders=80, size=4_000_000_000)
        grouped = {
            RES_GROUP_1080: [
                _result("The.Wire.S02E05.1080p.WEB-A", seeders=80, size=2_000_000_000),
                larger,
            ]
        }
        assert _pick(grouped) == larger


class TestNothing:
    def test_empty_grouping_is_none(self) -> None:
        assert _pick({}) is None

    def test_grouping_is_not_mutated(self) -> None:
        results = [
            _result("The.Wire.S02E05.1080p.WEB-A", seeders=40),
            _result("The.Wire.S02E05.1080p.WEB-B", seeders=80),
        ]
        grouped = {RES_GROUP_1080: list(results)}
        _pick(grouped)
        assert grouped[RES_GROUP_1080] == results


class TestSeasonPackRule:
    def test_accepts_single_season_pack_spellings(self) -> None:
        for name in (
            "The.Wire.S02.1080p.BluRay.x264-GRP",
            "The.Wire.S02.COMPLETE.1080p.WEB-DL",
            "The Wire Season 2 1080p",
            "The.Wire.Season.02.720p",
        ):
            assert is_exact_season_pack(name, SEASON), name

    def test_rejects_episodes_other_seasons_ranges_and_series(self) -> None:
        for name in (
            "The.Wire.S02E05.1080p.WEB",
            "The.Wire.S02E01-E05.1080p",
            "The.Wire.S03.1080p",
            "The.Wire.S01-S03.1080p.BluRay",
            "The.Wire.Complete.Series.1080p",
            "The.Wire.2002.1080p",
        ):
            assert not is_exact_season_pack(name, SEASON), name


class TestSeasonScope:
    def test_picks_the_most_seeded_pack_and_never_an_episode(self) -> None:
        pack = _result("The.Wire.S02.1080p.BluRay", seeders=40)
        bigger_pack = _result("The.Wire.S02.COMPLETE.1080p.WEB", seeders=90)
        episode = _result("The.Wire.S02E05.1080p.WEB", seeders=900)
        grouped = {RES_GROUP_1080: [episode, pack, bigger_pack]}
        assert _pick(grouped, episode=None) == bigger_pack

    def test_series_pack_is_never_picked_for_a_season(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S01-S05.1080p", seeders=900)]}
        assert _pick(grouped, episode=None) is None

    def test_seeder_floor_and_bucket_fallback_apply_to_packs(self) -> None:
        low = _result("The.Wire.S02.1080p.WEB", seeders=10)
        lower_bucket = _result("The.Wire.S02.720p.WEB", seeders=60)
        grouped = {RES_GROUP_1080: [low], RES_GROUP_720: [lower_bucket]}
        assert _pick(grouped, episode=None, min_seeders=50) == lower_bucket


class TestMovieReleaseRule:
    def test_accepts_movie_release_names(self) -> None:
        for name in ("The.Godfather.1972.1080p.BluRay", "The Godfather (1972) 2160p UHD"):
            assert is_movie_release(name), name

    def test_rejects_episodes_and_season_packs(self) -> None:
        for name in ("The.Godfather.S01E01.1080p", "The.Godfather.S01.1080p"):
            assert not is_movie_release(name), name


class TestMovieScope:
    def test_picks_the_most_seeded_movie_release(self) -> None:
        low = _result("The.Godfather.1972.1080p.WEB", seeders=40)
        high = _result("The.Godfather.1972.1080p.BluRay", seeders=90)
        grouped = {RES_GROUP_1080: [low, high]}
        assert (
            pick_best(
                grouped, season=None, episode=None, resolution=RES_GROUP_1080, min_seeders=NO_FLOOR
            )
            == high
        )

    def test_tv_named_release_is_never_picked_for_a_movie(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Godfather.S01E01.1080p", seeders=900)]}
        assert (
            pick_best(
                grouped, season=None, episode=None, resolution=RES_GROUP_1080, min_seeders=NO_FLOOR
            )
            is None
        )

    def test_seeder_floor_and_bucket_fallback_apply_to_movies(self) -> None:
        low = _result("The.Godfather.1972.1080p.WEB", seeders=10)
        lower_bucket = _result("The.Godfather.1972.720p.WEB", seeders=60)
        grouped = {RES_GROUP_1080: [low], RES_GROUP_720: [lower_bucket]}
        assert (
            pick_best(grouped, season=None, episode=None, resolution=RES_GROUP_1080, min_seeders=50)
            == lower_bucket
        )


class TestPreReleaseRule:
    def test_detects_cam_telesync_telecine_and_screener(self) -> None:
        for name in (
            "Dune.2026.HDCAM.1080p.x264",
            "Dune.2026.CAM.720p",
            "Dune.2026.HDTS.1080p",
            "Dune.2026.TELESYNC.1080p",
            "Dune.2026.HD-TC.1080p",
            "Dune.2026.DVDSCR.x264",
            "Dune.2026.PDVD",
            "Dune (2026) 720p HC DCPRip AAC5 1",
            "Dune.2026.DCP-Rip.1080p",
            "Dune.2026.WORKPRINT.x264",
            "Dune.2026.THEATER.RIP.720p",
            "Dune 2026 HQ S-Print 720p",
        ):
            assert is_pre_release(name), name

    def test_retail_and_web_releases_pass(self) -> None:
        for name in ("Dune.2026.1080p.WEB-DL", "Dune.2026.1080p.BluRay", "Dune.2026.WEBRip.1080p"):
            assert not is_pre_release(name), name


class TestPreReleaseNeverPicked:
    def test_movie_cam_is_skipped_for_a_lower_seeded_web_release(self) -> None:
        cam = _result("Dune.2026.HDCAM.1080p", seeders=900)
        web = _result("Dune.2026.1080p.WEB-DL", seeders=20)
        grouped = {RES_GROUP_1080: [cam, web]}
        assert (
            pick_best(
                grouped, season=None, episode=None, resolution=RES_GROUP_1080, min_seeders=NO_FLOOR
            )
            == web
        )

    def test_movie_with_only_cams_is_none(self) -> None:
        grouped = {
            RES_GROUP_1080: [_result("Dune.2026.HDCAM.1080p", seeders=900)],
            RES_GROUP_720: [_result("Dune.2026.TS.720p", seeders=500)],
        }
        assert (
            pick_best(
                grouped, season=None, episode=None, resolution=RES_GROUP_1080, min_seeders=NO_FLOOR
            )
            is None
        )

    def test_episode_telesync_is_never_picked(self) -> None:
        grouped = {RES_GROUP_1080: [_result("The.Wire.S02E05.HDTS.1080p", seeders=900)]}
        assert _pick(grouped) is None


class TestNoFallback:
    def test_order_is_the_contracts_tuple(self) -> None:
        assert PICK_RESOLUTION_ORDER == PICK_RESOLUTIONS

    def test_lower_bucket_is_not_taken(self) -> None:
        grouped = {RES_GROUP_720: [_result("Show.S02E05.720p.WEB")]}
        assert _pick(grouped, fallback=False) is None

    def test_requested_bucket_is_still_picked(self) -> None:
        exact = _result("Show.S02E05.1080p.WEB")
        grouped = {RES_GROUP_1080: [exact], RES_GROUP_720: [_result("Show.S02E05.720p.WEB", 900)]}
        assert _pick(grouped, fallback=False) == exact


class TestAbsoluteEpisode:
    def test_fansub_absolute_name_matches(self) -> None:
        fansub = _result("[SubsPlease] Jujutsu Kaisen - 48 (1080p) [8BC8D419].mkv", seeders=300)
        picked = pick_best(
            {RES_GROUP_1080: [fansub]},
            season=3,
            episode=1,
            absolute=48,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
        )
        assert picked == fansub

    def test_release_season_name_still_matches(self) -> None:
        scene = _result("[ToonsHub] Jujutsu Kaisen S03E01 1080p NF WEB-DL", seeders=900)
        fansub = _result("[SubsPlease] Jujutsu Kaisen - 48 (1080p) [8BC8D419].mkv", seeders=300)
        picked = pick_best(
            {RES_GROUP_1080: [fansub, scene]},
            season=3,
            episode=1,
            absolute=48,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
        )
        assert picked == scene

    def test_absolute_ignored_without_the_parameter(self) -> None:
        fansub = _result("[SubsPlease] Jujutsu Kaisen - 48 (1080p) [8BC8D419].mkv")
        assert (
            pick_best(
                {RES_GROUP_1080: [fansub]},
                season=3,
                episode=1,
                resolution=RES_GROUP_1080,
                min_seeders=NO_FLOOR,
            )
            is None
        )

    def test_other_absolute_number_does_not_match(self) -> None:
        fansub = _result("[SubsPlease] Jujutsu Kaisen - 49 (1080p) [5B3F837D].mkv")
        assert (
            pick_best(
                {RES_GROUP_1080: [fansub]},
                season=3,
                episode=1,
                absolute=48,
                resolution=RES_GROUP_1080,
                min_seeders=NO_FLOOR,
            )
            is None
        )


class TestPreferMultiAudio:
    def _grouped(self) -> tuple[TorrentResult, TorrentResult, dict[str, list[TorrentResult]]]:
        single = _result(f"Show.S{SEASON:02d}E{EPISODE:02d}.1080p.WEB", seeders=500)
        dual = _result(f"Show.S{SEASON:02d}E{EPISODE:02d}.1080p.Dual.Audio", seeders=40)
        dual = dual.model_copy(update={"multiAudio": True})
        return single, dual, {RES_GROUP_1080: [single, dual]}

    def test_preference_ranks_multi_audio_first(self) -> None:
        _, dual, grouped = self._grouped()
        picked = pick_best(
            grouped,
            season=SEASON,
            episode=EPISODE,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
            prefer_multi_audio=True,
        )
        assert picked == dual

    def test_without_preference_seeders_win(self) -> None:
        single, _, grouped = self._grouped()
        assert _pick(grouped) == single

    def test_preference_never_bypasses_the_seeder_floor(self) -> None:
        single, _, grouped = self._grouped()
        picked = pick_best(
            grouped,
            season=SEASON,
            episode=EPISODE,
            resolution=RES_GROUP_1080,
            min_seeders=HIGH_FLOOR,
            prefer_multi_audio=True,
        )
        assert picked == single


class TestCapture:
    """``quality=capture`` is for the time before a home release can exist."""

    CAM = _result("Heat.2026.1080p.HDCAM.x264-GRP", seeders=60)
    FAKE = _result("Heat.2026.1080p.WEB-DL.x264-GRP", seeders=900)

    def _capture(self, grouped: dict[str, list[TorrentResult]], **kwargs) -> TorrentResult | None:
        return pick_best(
            grouped,
            season=None,
            episode=None,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
            quality=ReleaseQuality.CAPTURE,
            **kwargs,
        )

    def test_takes_the_cam_and_not_the_fake(self) -> None:
        picked = self._capture({RES_GROUP_1080: [self.FAKE, self.CAM]})
        assert picked is not None and picked.fileName == self.CAM.fileName
        assert self._capture({RES_GROUP_1080: [self.FAKE]}) is None

    def test_one_without_a_resolution_is_the_last_resort(self) -> None:
        unlabelled = _result("Heat.2026.TELESYNC.x264-GRP")
        grouped = {RES_GROUP_OTHER: [unlabelled]}
        picked = self._capture(grouped)
        assert picked == unlabelled
        assert self._capture(grouped, fallback=False) is None

    def test_names_the_parser_does_not_know(self) -> None:
        assert is_pre_release("Heat.2026.HQCAM.1080p")
        for tag in ("TSRip", "HDTSRip", "HDTS.WEB-DL", "WEB.SCR", "WEBSCREENER"):
            assert is_pre_release(f"Heat.2026.{tag}.1080p"), tag
        assert is_pre_release("Heat.2026.PreDVD.Rip.x264")
        assert not is_pre_release("Heat.2026.1080p.DVDRip")

    def test_a_home_pick_skips_other_titles(self) -> None:
        other = _result("Heat.Wave.2026.1080p.WEB-DL", seeders=999)
        other.titleMatch = False
        wanted = _result("Heat.2026.720p.WEB-DL")
        picked = pick_best(
            {RES_GROUP_1080: [other], RES_GROUP_720: [wanted]},
            season=None,
            episode=None,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
        )
        assert picked == wanted


class TestLeftOut:
    HASH = "a" * 40

    def _best(self, exclude: list[str]) -> TorrentResult | None:
        failed = _result("The.Wire.S02E05.1080p.BAD", seeders=900)
        failed.fileUrl = f"magnet:?xt=urn:btih:{self.HASH}&dn=x"
        other = _result("The.Wire.S02E05.1080p.GOOD", seeders=20)
        return pick_best(
            {RES_GROUP_1080: [failed, other]},
            season=SEASON,
            episode=EPISODE,
            resolution=RES_GROUP_1080,
            min_seeders=NO_FLOOR,
            exclude=exclude,
        )

    @pytest.mark.parametrize("failed", [HASH, HASH.upper(), "the.wire.s02e05.1080p.bad"])
    def test_a_failed_copy_is_not_picked_again(self, failed: str) -> None:
        picked = self._best([failed])
        assert picked is not None and picked.fileName.endswith("GOOD")

    def test_nothing_left_out_picks_the_best(self) -> None:
        picked = self._best(["", "another"])
        assert picked is not None and picked.fileName.endswith("BAD")


class TestWhyNothing:
    EPISODE_1080 = "The.Wire.S02E05.1080p.WEB"
    EPISODE_480 = "The.Wire.S02E05.480p.WEB"

    def _why(
        self, grouped: dict[str, list[TorrentResult]], **kwargs: Any
    ) -> TorrentResult | MissReason:
        rule = {"resolution": RES_GROUP_1080, "min_seeders": HIGH_FLOOR, **kwargs}
        return pick_or_reason(grouped, season=SEASON, episode=EPISODE, **rule)

    def test_nothing_is_listed(self) -> None:
        other = {RES_GROUP_1080: [_result("The.Wire.S02E04.1080p.WEB", seeders=900)]}
        assert self._why({}) is MissReason.NOT_LISTED
        assert self._why(other) is MissReason.NOT_LISTED

    def test_too_few_share_it(self) -> None:
        grouped = {RES_GROUP_1080: [_result(self.EPISODE_1080, seeders=1)]}
        assert self._why(grouped) is MissReason.FEW_SHARERS

    def test_only_another_quality(self) -> None:
        below = {RES_GROUP_OTHER: [_result(self.EPISODE_480, seeders=900)]}
        above = {RES_GROUP_4K: [_result("The.Wire.S02E05.2160p.WEB", seeders=900)]}
        assert self._why(below) is MissReason.OTHER_QUALITY
        assert self._why(above) is MissReason.OTHER_QUALITY

    def test_the_nearest_miss_wins(self) -> None:
        grouped = {
            RES_GROUP_1080: [_result(self.EPISODE_1080, seeders=1)],
            RES_GROUP_OTHER: [_result(self.EPISODE_480, seeders=900)],
        }
        assert self._why(grouped) is MissReason.FEW_SHARERS

    def test_only_the_copy_that_failed(self) -> None:
        failed = {RES_GROUP_1080: [_result(self.EPISODE_1080, seeders=900)]}
        with_low = {**failed, RES_GROUP_OTHER: [_result(self.EPISODE_480)]}
        left_out = [self.EPISODE_1080]
        assert self._why(failed, exclude=left_out) is MissReason.FAILED_BEFORE
        assert self._why(with_low, exclude=left_out) is MissReason.OTHER_QUALITY


class TestAskedForByHand:
    HD = _result("Severance.S02E05.720p.WEB", seeders=3)
    SD = _result("Severance.S02E05.480p.WEB", seeders=20)
    UNNAMED = _result("Severance S02E05 HDTV", seeders=2)
    DEAD = _result("Severance.S02E05.1080p.WEB", seeders=0)

    def _ask(self, **options: bool) -> TorrentResult | MissReason:
        grouped = {
            RES_GROUP_1080: [self.DEAD],
            RES_GROUP_720: [self.HD],
            RES_GROUP_OTHER: [self.SD, self.UNNAMED],
        }
        return pick_or_reason(
            grouped, season=2, episode=5, resolution=RES_GROUP_1080, min_seeders=10, **options
        )

    def test_neither_unless_asked_for(self) -> None:
        assert self._ask() is MissReason.FEW_SHARERS

    def test_lower_quality_keeps_the_minimum(self) -> None:
        assert self._ask(lower_quality=True) is self.SD

    def test_few_sharers_stay_in_the_usual_quality(self) -> None:
        assert self._ask(any_seeders=True) is self.HD

    def test_enough_sharers_come_before_quality(self) -> None:
        assert self._ask(lower_quality=True, any_seeders=True) is self.SD

    def test_what_nobody_shares_is_never_taken(self) -> None:
        grouped = {RES_GROUP_1080: [self.DEAD]}
        picked = pick_or_reason(
            grouped,
            season=2,
            episode=5,
            resolution=RES_GROUP_1080,
            min_seeders=10,
            any_seeders=True,
        )
        assert picked is MissReason.FEW_SHARERS

    def test_lower_quality_comes_after_a_good_copy(self) -> None:
        good = _result("Severance.S02E05.720p.GOOD", seeders=11)
        grouped = {RES_GROUP_720: [good], RES_GROUP_OTHER: [self.SD]}
        picked = pick_or_reason(
            grouped,
            season=2,
            episode=5,
            resolution=RES_GROUP_1080,
            min_seeders=10,
            lower_quality=True,
        )
        assert picked is good
