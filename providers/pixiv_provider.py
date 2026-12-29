from pathlib import Path
from typing import List, Optional, Tuple

from pixiv_client import PixivClient
from .base import BaseSourceProvider, FeedMode


class PixivProvider(BaseSourceProvider):
    """Pixiv implementation of BaseSourceProvider."""

    source_id = "pixiv"
    display_name = "Pixiv"
    base_url = "https://www.pixiv.net"

    supports_anonymous_browse = False
    supports_bookmarks = True
    supports_follow = True
    supports_following_list = True
    supports_bookmark_tag_sync = True
    supports_auto_download = True
    supports_placeholder_repair = True
    supports_artist_page = True
    supports_tag_update = True

    def __init__(self, proxy: str = "", config=None):
        self._config = config
        self.client = PixivClient(proxy=proxy)
        self.client._config = config

    def get_feed_modes(self) -> List[FeedMode]:
        return [
            FeedMode("follow", "关注画师新作", requires_login=True),
            FeedMode("bookmarks", "我的收藏", requires_login=True),
            FeedMode("following_artists", "关注画师列表", requires_login=True),
            FeedMode("ranking", "每日排行榜", requires_login=True),
            FeedMode("recommended", "为你推荐", requires_login=True),
        ]

    def get_ranking_modes(self) -> List[FeedMode]:
        return [
            FeedMode("day", "日榜"),
            FeedMode("week", "周榜"),
            FeedMode("month", "月榜"),
            FeedMode("day_r18", "R-18 日榜"),
        ]

    def download_image_bytes(
        self, url: str, timeout: int = 30, retries: int = 4, progress_cb=None,
        auto_download: bool = False,
    ) -> bytes:
        return self.client.download_image_bytes(
            url, timeout=timeout, retries=retries, progress_cb=progress_cb
        )

    def get_preview_url(self, illust: dict, page_index: int) -> str:
        """Prefer Pixiv's compressed large/master1200 URL for faster previews."""
        large_url = illust.get("large_url") or ""
        urls = list(illust.get("original_urls") or [])
        original_url = urls[page_index] if 0 <= page_index < len(urls) else ""
        if page_index == 0 and large_url:
            return large_url
        if "/img-original/" in original_url:
            stem = original_url.replace("/img-original/", "/img-master/", 1)
            dot = stem.rfind(".")
            if dot > 0:
                return stem[:dot] + "_master1200.jpg"
        return large_url or original_url

    def create_login_dialog(self, account_config, parent=None):
        from ui.login_dialog import LoginDialog
        return LoginDialog(self.client, account_config, parent)

    def create_restore_worker(self, account_config):
        from workers import LoginWorker
        token = (account_config.get("refresh_token", "") or "").strip()
        if not token:
            return None
        return LoginWorker(self.client, token, account_config.get("proxy", ""))

    def work_url(self, illust_id):
        return f"{self.base_url}/artworks/{int(illust_id)}"

    def artist_url(self, artist_id):
        return f"{self.base_url}/users/{int(artist_id)}"

    def get_work_links(self, illust):
        iid = int(illust.get("illust_id") or 0)
        if not iid:
            return []
        return [{
            "link_type": "pixiv_illust",
            "external_id": str(iid),
            "url": self.work_url(iid),
        }]

    def resolve_artist_links(self, artist_id, artist_name="", artist_account=""):
        aid = int(artist_id or 0)
        if not aid:
            return []
        return [{
            "link_type": "pixiv_user",
            "external_id": str(aid),
            "url": self.artist_url(aid),
        }]

    @property
    def is_logged_in(self) -> bool:
        return self.client.is_logged_in

    def set_proxy(self, proxy: str) -> None:
        self.client.set_proxy(proxy)

    def login_with_refresh_token(self, refresh_token: str) -> dict:
        return self.client.login_with_refresh_token(refresh_token)

    def get_all_following_artists(
        self, include_private: bool = True, delay: float = 0.35
    ) -> List[dict]:
        return self.client.get_all_following_artists(
            include_private=include_private, delay=delay
        )

    def get_artist_illusts(
        self,
        artist_id: int,
        max_pages: int = 0,
        delay: float = 0.35,
        stop_check=None,
    ) -> List[dict]:
        items = self.client.get_artist_illusts(
            artist_id=artist_id,
            max_pages=max_pages,
            delay=delay,
            stop_check=stop_check,
        )
        for it in items:
            it["source"] = self.source_id
        return items

    def get_illust_detail(self, illust_id: int) -> dict:
        detail = self.client.get_illust_detail(illust_id)
        detail["source"] = self.source_id
        return detail

    def fetch_web_illust_detail(self, illust_id: int):
        detail, status = self.client.fetch_web_illust_detail(illust_id)
        if detail:
            detail["source"] = self.source_id
        return detail, status

    def resolve_downloadable_illust(self, illust_or_id):
        detail, status = self.client.resolve_downloadable_illust(illust_or_id)
        if detail:
            detail["source"] = self.source_id
        return detail, status

    def fetch_online_feed(
        self,
        mode: str = "follow",
        keyword: str = "",
        ranking_mode: str = "day",
        search_sort: str = "date_desc",
        artist_id: Optional[int] = None,
        artist_name: str = "",
        artist_account: str = "",
        next_qs: Optional[dict] = None,
    ) -> Tuple[List[dict], Optional[dict]]:
        items, cursor = self.client.fetch_online_feed(
            mode=mode,
            keyword=keyword,
            ranking_mode=ranking_mode,
            search_sort=search_sort,
            artist_id=artist_id,
            next_qs=next_qs,
        )
        for it in items:
            it["source"] = self.source_id
        return items, cursor

    def download_thumbnail_to_cache(self, illust_id: int, url: str) -> Optional[Path]:
        return self.client.download_thumbnail_to_cache(illust_id, url)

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
        config=None,
        auto_download: bool = False,
    ) -> Tuple[int, int]:
        illust = dict(illust)
        illust["source"] = self.source_id
        config = config if config is not None else self._config
        return self.client.download_illust_to_library(
            illust=illust,
            download_dir=download_dir,
            db=db,
            skip_existing=skip_existing,
            write_sidecar_json=write_sidecar_json,
            delay=delay,
            stop_check=stop_check,
            progress_cb=progress_cb,
            config=config,
        )

    def add_bookmark(self, illust_id: int, restrict: str = "public") -> None:
        self.client.add_bookmark(illust_id, restrict=restrict)

    def remove_bookmark(self, illust_id: int) -> None:
        self.client.remove_bookmark(illust_id)

    def follow_artist(self, artist_id: int, restrict: str = "public") -> None:
        self.client.follow_artist(artist_id, restrict=restrict)

    def unfollow_artist(self, artist_id: int) -> None:
        self.client.unfollow_artist(artist_id)

    def download_preview_to_cache(self, illust_id: int, page_index: int, url: str) -> Optional[Path]:
        return self.client.download_preview_to_cache(illust_id, page_index, url)

    def fetch_following_artists_page(
        self, restrict: str = "public", next_qs: Optional[dict] = None
    ) -> Tuple[List[dict], Optional[dict]]:
        return self.client.fetch_following_artists_page(restrict=restrict, next_qs=next_qs)

    def get_cached_thumb_path(self, illust_id: int) -> Optional[Path]:
        return self.client.get_cached_thumb_path(illust_id)

    def download_avatar_to_cache(self, artist_id: int, url: str) -> Optional[Path]:
        return self.client.download_avatar_to_cache(artist_id, url)

    def get_cached_avatar_path(self, artist_id: int) -> Optional[Path]:
        return self.client.get_cached_avatar_path(artist_id)

    def fetch_artist_avatar_path(self, artist_id: int, fallback_url: str = "") -> Optional[Path]:
        return self.client.fetch_artist_avatar_path(artist_id, fallback_url)

    def sync_online_bookmarks_incremental(
        self,
        db,
        max_pages: int = 30,
        stop_after_existing: int = 5,
        delay: float = 0.35,
        full: bool = False,
        progress_cb=None,
    ) -> dict:
        return self.client.sync_online_bookmarks_incremental(
            db=db,
            max_pages=max_pages,
            stop_after_existing=stop_after_existing,
            delay=delay,
            full=full,
            progress_cb=progress_cb,
        )
