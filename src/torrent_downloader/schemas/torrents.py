"""Schemas for torrent search results returned by the qBittorrent plugin search."""

from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, field_validator


class TorrentResult(BaseModel):
    """A single torrent entry as returned by the qBittorrent search plugin."""

    fileName: str
    fileUrl: str
    nbSeeders: int
    nbLeechers: int
    siteUrl: str
    descrLink: str
    fileSize: int
    languages: list[str] = []
    """Audio languages parsed from the name (PTN names); empty when untagged."""
    multiAudio: bool = False
    """More than one audio track (``MULTi`` / ``DUAL``), usually incl. the original."""
    titleMatch: bool | None = None
    """Whether the name is for the requested title; None when no title was given."""
    pubDate: int | None = None
    """When it was uploaded, in Unix seconds, as the site says; not above 0 when unknown."""
    resolution: str | None = None
    """The resolution group it was put in."""

    @field_validator("pubDate", mode="before")
    @classmethod
    def _only_a_number(cls, value: Any) -> int | None:
        """Plugins write what they like; a strange date must not cost the result."""
        return value if isinstance(value, int) else None

    @property
    def uploaded_on(self) -> date | None:
        if self.pubDate is None or self.pubDate <= 0:
            return None
        try:
            return datetime.fromtimestamp(self.pubDate, UTC).date()
        except (OverflowError, OSError, ValueError):
            return None


class TorrentSearchResponse(BaseModel):
    """Envelope returned by the /search/torrents endpoint, keyed by resolution group."""

    status: str
    message: str
    data: dict[str, list[TorrentResult]]
