from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse


class ProviderError(RuntimeError):
    """Base class for errors raised by source providers."""


class UnsupportedCapabilityError(ProviderError):
    """Raised when the active site does not support an optional feature."""


class UnavailableIllustError(ProviderError):
    """Raised when an artwork is confirmed deleted, private, or restricted."""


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


@dataclass
class FeedMode:
    """Declarative description of one online-browsing mode offered by a site."""

    id: str
    label: str
    requires_keyword: bool = False
    requires_login: bool = False


class BaseSourceProvider(ABC):
    """Abstract base class for any image website source.

    To add a new website (e.g. Danbooru, Gelbooru, Yande.re, ATFBooru, Twitter/X):
    1. Create providers/<site>_provider.py subclassing BaseSourceProvider.
    2. Register it in providers/registry.py -> create_default_registry().

    The artwork dict exchanged with the UI (``fetch_online_feed`` items,
    ``get_illust_detail``, etc.) follows the schema of ``NormalizedWork`` plus
    these optional online-only keys:
        is_bookmarked, artist_is_followed, artist_avatar_url, sanity_level
    """

    source_id: str = ""
    display_name: str = ""
    base_url: str = ""

    # ---- Capability flags -------------------------------------------------
    # The UI reads these flags to decide which controls to show for the site.
    # A site that can be browsed without an account (e.g. booru sites that
    # only hide R-18 posts from guests) sets this to True.  Bookmark/follow
    # operations still require ``is_logged_in`` to be True.
    supports_anonymous_browse: bool = False
    supports_bookmarks: bool = False
    supports_follow: bool = False
    supports_following_list: bool = False
    supports_bookmark_tag_sync: bool = False
    supports_auto_download: bool = False
    supports_placeholder_repair: bool = False
    supports_artist_page: bool = False
    supports_tag_update: bool = False
    supports_tag_blacklist: bool = False
    # Whether feed payloads carry a trustworthy per-work bookmark flag.
    # Pixiv's app API omits it on feed items, so the UI keeps its own cache.
    feed_reports_bookmark_state: bool = False
    follow_requires_login: bool = True

    # ---- Feed mode declaration -------------------------------------------
    def get_feed_modes(self) -> List[FeedMode]:
        """Return the online browse modes supported by this site (first = default)."""
        return [FeedMode("latest", "最新作品")]

    def get_ranking_modes(self) -> List[FeedMode]:
        """Return ranking sub-modes used when a mode with id ``ranking`` is active."""
        return []

    # ---- Account / login hooks -------------------------------------------
    def create_login_dialog(self, account_config, parent=None):
        """Return a dialog with a logged_in(dict) signal, or None if unsupported.

        The dialog should save credentials through account_config.
        """
        return None

    def create_restore_worker(self, account_config):
        """Return an unstarted worker with finished_ok(dict) and failed(str), or None."""
        return None

    def apply_account_info(self, info: dict) -> None:
        """Called after a successful login so the provider can refresh its session.

        Providers that restore their session at construction time (e.g. cookie
        or API-key based sites) can override this to apply fresh credentials.
        """
        return None

    # ---- Public URLs ------------------------------------------------------
    def work_url(self, illust_id: int) -> str:
        """Return the public page URL, or an empty string if unavailable."""
        return ""

    def artist_url(self, artist_id: int) -> str:
        return ""

    def get_work_links(self, illust: dict) -> List[dict]:
        return []

    def resolve_artist_links(
        self, artist_id: int, artist_name: str = "", artist_account: str = ""
    ) -> List[dict]:
        return []

    def register_artist(self, artist_id: int, artist_name: str = "", artist_account: str = ""):
        """Optional hook to teach providers how a synthetic artist ID maps to a site tag."""
        return None

    def get_preview_url(self, illust: dict, page_index: int) -> str:
        """Return the preferred URL used for on-line preview of one page."""
        urls = list(illust.get("original_urls") or [])
        if 0 <= page_index < len(urls):
            return urls[page_index]
        return illust.get("large_url") or illust.get("thumb_url") or ""

    # ---- Session / HTTP ---------------------------------------------------
    @property
    @abstractmethod
    def is_logged_in(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def set_proxy(self, proxy: str) -> None:
        raise NotImplementedError

    def download_image_bytes(
        self, url: str, timeout: int = 30, retries: int = 4, progress_cb=None,
        auto_download: bool = False,
    ) -> bytes:
        """Download raw bytes of an image URL (shared by preview/download helpers)."""
        raise NotImplementedError

    # ---- Browsing / metadata ---------------------------------------------
    def get_all_following_artists(
        self, include_private: bool = True, delay: float = 0.35
    ) -> List[dict]:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持获取关注画师列表"
        )

    def get_artist_illusts(
        self,
        artist_id: int,
        max_pages: int = 0,
        delay: float = 0.35,
        stop_check=None,
    ) -> List[dict]:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持画师作品列表"
        )

    def fetch_following_artists_page(
        self, restrict: str = "public", next_qs: Optional[dict] = None
    ) -> Tuple[List[dict], Optional[dict]]:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持关注画师列表"
        )

    @abstractmethod
    def get_illust_detail(self, illust_id: int) -> dict:
        raise NotImplementedError

    @abstractmethod
    def fetch_online_feed(
        self,
        mode: str = "latest",
        keyword: str = "",
        ranking_mode: str = "",
        search_sort: str = "date_desc",
        artist_id: Optional[int] = None,
        artist_name: str = "",
        artist_account: str = "",
        next_qs: Optional[dict] = None,
    ) -> Tuple[List[dict], Optional[dict]]:
        raise NotImplementedError

    def resolve_downloadable_illust(self, illust_or_id) -> Tuple[Optional[dict], str]:
        """Return ``(resolved_illust, status)`` where status is ok/unavailable/error.

        The default implementation accepts a ready dict and otherwise fetches
        the detail via ``get_illust_detail``.  Sites with placeholder-image
        quirks (Pixiv) override this.
        """
        if isinstance(illust_or_id, dict):
            return illust_or_id, "ok"
        try:
            return self.get_illust_detail(int(illust_or_id)), "ok"
        except UnavailableIllustError:
            return None, "unavailable"
        except RuntimeError:
            return None, "unavailable"
        except Exception:
            return None, "error"

    # ---- Online interactions (optional, capability gated in UI) ----------
    def add_bookmark(self, illust_id: int, restrict: str = "public") -> None:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持收藏作品"
        )

    def remove_bookmark(self, illust_id: int) -> None:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持取消收藏"
        )

    def follow_artist(self, artist_id: int, restrict: str = "public") -> None:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持关注画师"
        )

    def unfollow_artist(self, artist_id: int) -> None:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持取消关注画师"
        )

    def sync_online_bookmarks_incremental(
        self,
        db,
        max_pages: int = 30,
        stop_after_existing: int = 5,
        delay: float = 0.35,
        full: bool = False,
        progress_cb=None,
    ) -> dict:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持同步线上收藏标签"
        )

    # ---- Site tag blacklist (optional) ------------------------------------
    def get_blacklist_tags(self) -> List[str]:
        return []

    def set_blacklist_tags(self, tags: List[str]) -> None:
        raise UnsupportedCapabilityError(
            f"{self.display_name or self.source_id} 不支持标签黑名单"
        )

    def is_blacklist_enabled(self) -> bool:
        return True

    def set_blacklist_enabled(self, enabled: bool) -> None:
        """Persist the on/off switch for the online tag blacklist (if supported)."""
        return None

    def is_tag_blacklisted(self, tag: str) -> bool:
        key = (tag or "").strip().lower()
        if not key:
            return False
        return any(str(t).strip().lower() == key for t in self.get_blacklist_tags())

    def add_blacklist_tag(self, tag: str) -> List[str]:
        key = (tag or "").strip()
        tags = list(self.get_blacklist_tags())
        if key and not any(str(t).strip().lower() == key.lower() for t in tags):
            tags.append(key)
            self.set_blacklist_tags(tags)
        return list(self.get_blacklist_tags())

    def remove_blacklist_tag(self, tag: str) -> List[str]:
        key = (tag or "").strip().lower()
        tags = [t for t in self.get_blacklist_tags() if str(t).strip().lower() != key]
        self.set_blacklist_tags(tags)
        return list(self.get_blacklist_tags())

    # ---- Media caches (optional; providers may override with shared helpers)
    def get_cached_thumb_path(self, illust_id: int) -> Optional[Path]:
        return None

    def get_cached_avatar_path(self, artist_id: int) -> Optional[Path]:
        return None

    def download_avatar_to_cache(self, artist_id: int, url: str) -> Optional[Path]:
        return None

    def fetch_artist_avatar_path(
        self, artist_id: int, fallback_url: str = ""
    ) -> Optional[Path]:
        if fallback_url:
            return self.download_avatar_to_cache(artist_id, fallback_url)
        return None

    def download_preview_to_cache(
        self, illust_id: int, page_index: int, url: str
    ) -> Optional[Path]:
        """Default preview cache: ``online_preview_cache/<source>_<id>_p<n>.<ext>``."""
        if not url:
            return None
        import config as _cfg

        preview_dir = _cfg.ONLINE_PREVIEW_CACHE_DIR
        preview_dir.mkdir(parents=True, exist_ok=True)
        ext = Path(urlparse(url).path).suffix or ".jpg"
        cache_path = preview_dir / f"{self.source_id}_{illust_id}_p{page_index}{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path
        try:
            data = self.download_image_bytes(url, timeout=30)
            cache_path.write_bytes(data)
            return cache_path
        except Exception:
            return None

    # ---- Download / persistence ------------------------------------------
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
        progress_cb=None,
        auto_download: bool = False,
    ) -> Tuple[int, int]:
        raise NotImplementedError
