from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class NormalizedWork:
    """Unified artwork metadata schema shared across Pixiv and future sites."""

    source: str
    illust_id: int
    artist_id: int
    artist_name: str
    title: str
    tags: List[Dict[str, str]] = field(default_factory=list)
    width: int = 0
    height: int = 0
    page_count: int = 1
    create_date: str = ""
    total_bookmarks: int = 0
    total_view: int = 0
    x_restrict: int = 0
    caption: str = ""
    thumb_url: str = ""
    large_url: str = ""
    original_urls: List[str] = field(default_factory=list)
    artist_account: str = ""
    type: str = "illust"

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "illust_id": self.illust_id,
            "artist_id": self.artist_id,
            "artist_name": self.artist_name,
            "artist_account": self.artist_account,
            "title": self.title,
            "type": self.type,
            "create_date": self.create_date,
            "page_count": self.page_count,
            "width": self.width,
            "height": self.height,
            "total_bookmarks": self.total_bookmarks,
            "total_view": self.total_view,
            "x_restrict": self.x_restrict,
            "caption": self.caption,
            "tags": self.tags,
            "thumb_url": self.thumb_url,
            "large_url": self.large_url,
            "original_urls": self.original_urls,
        }


@dataclass
class FeedResult:
    items: List[dict]
    next_cursor: Optional[dict] = None


class BaseSourceProvider(ABC):
    """Abstract base class for any image website source.

    To add a new website later (e.g. Danbooru, Gelbooru, Yande.re, Twitter/X):
    1. Create providers/<site>_provider.py subclassing BaseSourceProvider.
    2. Register it in providers/registry.py -> create_default_registry().
    """

    source_id: str = ""
    display_name: str = ""
    base_url: str = ""

    def create_login_dialog(self, account_config, parent=None):
        """Return a dialog with a logged_in(dict) signal, or None if unsupported.

        The dialog should save credentials through account_config.
        """
        return None

    def create_restore_worker(self, account_config):
        """Return an unstarted worker with finished_ok(dict) and failed(str), or None."""
        return None

    def work_url(self, illust_id: int) -> str:
        """Return the public page URL, or an empty string if unavailable."""
        return ""

    def artist_url(self, artist_id: int) -> str:
        return ""

    @property
    @abstractmethod
    def is_logged_in(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def set_proxy(self, proxy: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_all_following_artists(
        self, include_private: bool = True, delay: float = 0.35
    ) -> List[dict]:
        raise NotImplementedError

    @abstractmethod
    def get_artist_illusts(
        self,
        artist_id: int,
        max_pages: int = 0,
        delay: float = 0.35,
        stop_check=None,
    ) -> List[dict]:
        raise NotImplementedError

    @abstractmethod
    def get_illust_detail(self, illust_id: int) -> dict:
        raise NotImplementedError

    @abstractmethod
    def fetch_online_feed(
        self,
        mode: str = "follow",
        keyword: str = "",
        ranking_mode: str = "day",
        search_sort: str = "date_desc",
        artist_id: Optional[int] = None,
        next_qs: Optional[dict] = None,
    ) -> Tuple[List[dict], Optional[dict]]:
        raise NotImplementedError

    @abstractmethod
    def download_thumbnail_to_cache(self, illust_id: int, url: str) -> Optional[Path]:
        raise NotImplementedError

    @abstractmethod
    def download_illust_to_library(
        self,
        illust: dict,
        download_dir: str,
        db,
        skip_existing: bool = True,
        write_sidecar_json: bool = True,
        delay: float = 0.2,
        stop_check=None,
    ) -> Tuple[int, int]:
        raise NotImplementedError
