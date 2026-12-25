"""The Discover lists that are not genres: which are on offer on a day, and what
each asks TMDB. See ``docs/specs/discover-lists.md`` in the workspace repo."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from medialab_contracts import DiscoverList, MediaType

GENRE_ANIMATION: int = 16
GENRE_FAMILY: int = 10751
GENRE_HORROR: int = 27
GENRE_KIDS_SHOWS: int = 10762
GENRE_ROMANCE: int = 10749

KEYWORD_CHRISTMAS: int = 207317
KEYWORD_HALLOWEEN: int = 3335
KEYWORD_SNOW: int = 10794
KEYWORD_SUMMER: int = 13088
KEYWORD_SUMMER_VACATION: int = 14714
KEYWORD_WINTER: int = 1442

MOVIE_MIN_VOTES: int = 200
SHOW_MIN_VOTES: int = 20
"""Few shows carry a seasonal keyword, so the bar is low."""
CLASSIC_MIN_VOTES: int = 3000
"""Keeps a film with a handful of perfect scores from leading."""

SORT_POPULAR: str = "popularity.desc"
SORT_BEST_RATED: str = "vote_average.desc"
RATING_COUNTRY: str = "US"
ANY_OF: str = "|"

MonthDay = tuple[int, int]


@dataclass(frozen=True)
class Season:
    listing: DiscoverList
    first: MonthDay
    last: MonthDay

    def includes(self, day: date) -> bool:
        return self.first <= (day.month, day.day) <= self.last


# The first that includes the day is shown, so Valentine's goes before Winter.
SEASONS: tuple[Season, ...] = (
    Season(DiscoverList.VALENTINES, (2, 1), (2, 14)),
    Season(DiscoverList.WINTER, (1, 1), (3, 19)),
    Season(DiscoverList.SUMMER, (6, 21), (8, 31)),
    Season(DiscoverList.HALLOWEEN, (10, 1), (10, 31)),
    Season(DiscoverList.CHRISTMAS, (11, 20), (12, 31)),
)


@dataclass(frozen=True)
class ListQuery:
    """One TMDB discover query."""

    params: dict[str, Any]
    out_at_home: bool = False


def _any_of(*keywords: int) -> str:
    return ANY_OF.join(str(keyword) for keyword in keywords)


def _popular(min_votes: int, **filters: Any) -> dict[str, Any]:
    return {"sort_by": SORT_POPULAR, "vote_count.gte": min_votes, **filters}


_MOVIES: dict[DiscoverList, tuple[ListQuery, ...]] = {
    DiscoverList.VALENTINES: (
        ListQuery(_popular(MOVIE_MIN_VOTES, with_genres=GENRE_ROMANCE), out_at_home=True),
        ListQuery(
            {
                "sort_by": SORT_BEST_RATED,
                "vote_count.gte": CLASSIC_MIN_VOTES,
                "with_genres": GENRE_ROMANCE,
                "without_genres": GENRE_ANIMATION,
            },
            out_at_home=True,
        ),
    ),
    DiscoverList.SUMMER: (
        ListQuery(
            _popular(
                MOVIE_MIN_VOTES,
                with_keywords=_any_of(KEYWORD_SUMMER, KEYWORD_SUMMER_VACATION),
                without_genres=GENRE_HORROR,
            )
        ),
    ),
    DiscoverList.HALLOWEEN: (
        ListQuery(_popular(MOVIE_MIN_VOTES, with_keywords=KEYWORD_HALLOWEEN)),
    ),
    DiscoverList.CHRISTMAS: (
        ListQuery(_popular(MOVIE_MIN_VOTES, with_keywords=KEYWORD_CHRISTMAS)),
    ),
    DiscoverList.WINTER: (
        ListQuery(
            _popular(
                MOVIE_MIN_VOTES,
                with_keywords=_any_of(KEYWORD_WINTER, KEYWORD_SNOW),
                without_keywords=KEYWORD_CHRISTMAS,
                without_genres=GENRE_HORROR,
            )
        ),
    ),
    DiscoverList.KIDS: (
        ListQuery(
            _popular(
                MOVIE_MIN_VOTES,
                with_genres=GENRE_FAMILY,
                certification_country=RATING_COUNTRY,
                certification=ANY_OF.join(("G", "PG")),
            )
        ),
    ),
}
_SHOWS: dict[DiscoverList, tuple[ListQuery, ...]] = {
    DiscoverList.HALLOWEEN: (ListQuery(_popular(SHOW_MIN_VOTES, with_keywords=KEYWORD_HALLOWEEN)),),
    DiscoverList.CHRISTMAS: (ListQuery(_popular(SHOW_MIN_VOTES, with_keywords=KEYWORD_CHRISTMAS)),),
    DiscoverList.KIDS: (ListQuery(_popular(SHOW_MIN_VOTES, with_genres=GENRE_KIDS_SHOWS)),),
}
QUERIES: dict[MediaType, dict[DiscoverList, tuple[ListQuery, ...]]] = {
    MediaType.MOVIE: _MOVIES,
    MediaType.SHOW: _SHOWS,
}


def lists_on(day: date, media_type: MediaType) -> list[DiscoverList]:
    """Trending, the season's list when there is one, then Kids."""
    season = next((season.listing for season in SEASONS if season.includes(day)), None)
    offered = [DiscoverList.TRENDING, season, DiscoverList.KIDS]
    known = QUERIES[media_type].keys() | {DiscoverList.TRENDING}
    return [listing for listing in offered if listing in known]
