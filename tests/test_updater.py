import io
import json
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

import rollback_tool
import updater


ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>v1.23.0 更新</title>
    <updated>2026-02-01T00:00:00Z</updated>
    <link rel="alternate" type="text/html" href="https://github.com/o/r/releases/tag/v1.23.0" />
    <content type="html">&lt;p&gt;中文更新说明&lt;/p&gt;</content>
  </entry>
  <entry>
    <title>v1.22.0 更新</title>
    <updated>2026-01-01T00:00:00Z</updated>
    <link rel="alternate" type="text/html" href="https://github.com/o/r/releases/tag/v1.22.0" />
    <content type="html">&lt;p&gt;旧版本说明&lt;/p&gt;</content>
  </entry>
</feed>
"""


class FakeResponse:
    def __init__(
        self,
        status_code=200,
        *,
        url="",
        text=None,
        content=None,
        headers=None,
        json_data=None,
        chunks=None,
    ):
        self.status_code = status_code
        self.url = url
        self.headers = headers or {}
        if content is None:
            content = (text or "").encode("utf-8")
        self.content = content
        self._text = text
        self._json = json_data
        self._chunks = chunks or []
        self.closed = False

    @property
    def ok(self):
        return 200 <= self.status_code < 400

    @property
    def text(self):
        if self._text is not None:
            return self._text
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        if self._json is not None:
            return self._json
        return json.loads(self.text)

    def iter_content(self, chunk_size=65536):
        if self._chunks:
            for chunk in self._chunks:
                yield chunk
        else:
            yield self.content

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.proxies = {}
        self.headers = {}
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.handler(url, kwargs, len(self.calls))

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False


def _write_zip(path: Path, files: dict):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            zf.writestr(name, data)


class GitHubNetworkTests(unittest.TestCase):
    def test_check_update_falls_back_to_web_when_api_rate_limited(self):
        atom_bytes = ATOM_XML.encode("utf-8")

        def handler(url, _kwargs, _count):
            if "api.github.com/repos/o/r/releases/latest" in url:
                return FakeResponse(
                    403,
                    headers={"X-RateLimit-Remaining": "0"},
                    text='{"message":"API rate limit exceeded"}',
                )
            if url.endswith("/releases.atom"):
                return FakeResponse(
                    200,
                    content=atom_bytes,
                    text="\u00e4\u00b8\u00ad\u00e6\u0096\u0087",  # simulate wrong ISO-8859-1 decoding
                )
            if url.endswith("/releases/latest"):
                return FakeResponse(
                    200,
                    url="https://github.com/o/r/releases/tag/v1.23.0",
                    text="<html></html>",
                )
            if "/releases/expanded_assets/v1.23.0" in url:
                return FakeResponse(
                    200,
                    text=(
                        '<a href="/o/r/releases/download/v1.23.0/'
                        'PixivDesktopApp_v1.23.0.zip">zip</a>'
                    ),
                )
            raise AssertionError(f"unexpected URL: {url}")

        session = FakeSession(handler)
        with patch.object(updater, "_new_github_session", return_value=session):
            info = updater.check_github_update("o/r", "1.22.2")

        self.assertEqual(info["source"], "web")
        self.assertEqual(info["latest_version"], "1.23.0")
        self.assertTrue(info["download_url"].endswith("PixivDesktopApp_v1.23.0.zip"))
        self.assertIn("中文更新说明", info["notes"])
        self.assertTrue(any("api.github.com" in url for url, _ in session.calls))
        self.assertTrue(any(url.endswith("/releases.atom") for url, _ in session.calls))

    def test_list_releases_falls_back_to_web_for_older_versions(self):
        def handler(url, _kwargs, _count):
            if "api.github.com/repos/o/r/releases" in url:
                return FakeResponse(
                    403,
                    headers={"X-RateLimit-Remaining": "0"},
                    text='{"message":"API rate limit exceeded"}',
                )
            if url.endswith("/releases.atom"):
                return FakeResponse(200, text=ATOM_XML)
            if "/releases/expanded_assets/v1.22.0" in url:
                return FakeResponse(
                    200,
                    text=(
                        '<a href="/o/r/releases/download/v1.22.0/'
                        'PixivDesktopApp_v1.22.0.zip">zip</a>'
                    ),
                )
            raise AssertionError(f"unexpected URL: {url}")

        session = FakeSession(handler)
        with patch.object(updater, "_new_github_session", return_value=session):
            releases = updater.list_github_releases("o/r", "1.22.2")

        self.assertEqual([r["tag_name"] for r in releases], ["v1.22.0"])
        self.assertTrue(releases[0]["has_asset"])
        self.assertTrue(releases[0]["download_url"].endswith("PixivDesktopApp_v1.22.0.zip"))
        self.assertIn("旧版本说明", releases[0]["notes"])
        self.assertFalse(any("v1.23.0" in url for url, _ in session.calls))

    def test_check_update_not_found_is_reported_clearly(self):
        session = FakeSession(lambda url, _kwargs, _count: FakeResponse(404, text="not found"))
        with patch.object(updater, "_new_github_session", return_value=session):
            with self.assertRaises(RuntimeError) as ctx:
                updater.check_github_update("o/r", "1.0.0")
        self.assertIn("未在 GitHub 仓库 o/r 找到已发布的 Release", str(ctx.exception))

    def test_download_release_asset_retries_and_verifies(self):
        responses = [
            FakeResponse(500, text="temporary failure"),
            FakeResponse(
                200,
                headers={"content-length": "5"},
                chunks=[b"ab", b"cde"],
            ),
        ]
        session = FakeSession(lambda _url, _kwargs, _count: responses.pop(0))
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            updates_dir = Path(tmp)
            with (
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "_new_github_session", return_value=session),
                patch.object(updater.time, "sleep", lambda _seconds: None),
            ):
                path = updater.download_github_release_asset(
                    "https://github.com/o/r/releases/download/v1/x.zip",
                    "x.zip",
                    progress_cb=lambda done, total: progress.append((done, total)),
                )
            self.assertEqual(path.read_bytes(), b"abcde")
            self.assertFalse(path.with_name("x.zip.part").exists())
            self.assertEqual(progress[-1], (5, 5))
        self.assertEqual(len(session.calls), 2)

    def test_download_release_asset_reports_rate_limit(self):
        session = FakeSession(
            lambda _url, _kwargs, _count: FakeResponse(
                403, text='{"message":"API rate limit exceeded"}'
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            updates_dir = Path(tmp)
            with (
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "_new_github_session", return_value=session),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    updater.download_github_release_asset(
                        "https://github.com/o/r/releases/download/v1/x.zip", "x.zip"
                    )
            self.assertIn("限流", str(ctx.exception))
            self.assertFalse((updates_dir / "x.zip").exists())
            self.assertFalse((updates_dir / "x.zip.part").exists())

    def test_proxy_resolution_uses_explicit_or_system_proxy(self):
        with patch.object(
            updater, "getproxies", return_value={"http": "127.0.0.1:7890"}
        ):
            session = updater._new_github_session("")
            try:
                self.assertEqual(session.proxies.get("https"), "http://127.0.0.1:7890")
            finally:
                session.close()

            session = updater._new_github_session("socks5://127.0.0.1:1080")
            try:
                self.assertEqual(session.proxies.get("http"), "socks5://127.0.0.1:1080")
                self.assertEqual(session.proxies.get("https"), "socks5://127.0.0.1:1080")
            finally:
                session.close()


class FrozenUpdateTests(unittest.TestCase):
    def test_frozen_local_update_stages_runtime_and_updates_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            updates_dir = root / "updates"
            backups_dir = root / "backups"
            app.mkdir()
            updates_dir.mkdir()
            backups_dir.mkdir()
            (app / "PixivDesktopApp.exe").write_bytes(b"old-exe")
            (app / "_internal").mkdir()
            (app / "_internal" / "old.dll").write_bytes(b"old-dll")
            (app / "version.py").write_text('APP_VERSION = "1.0.0"\n', encoding="utf-8")
            (app / "app.py").write_text("OLD", encoding="utf-8")

            zip_path = updates_dir / "PixivDesktopApp_v2.0.0.zip"
            _write_zip(
                zip_path,
                {
                    "PixivDesktopApp/PixivDesktopApp.exe": b"new-exe",
                    "PixivDesktopApp/_internal/new.dll": b"new-dll",
                    "PixivDesktopApp/_internal/only_new.dll": b"new-dll2",
                    "PixivDesktopApp/version.py": 'APP_VERSION = "2.0.0"\n',
                    "PixivDesktopApp/app.py": "NEW",
                },
            )
            logs = []
            with (
                patch.object(updater, "APP_DIR", app),
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "BACKUPS_DIR", backups_dir),
                patch.object(updater, "is_frozen_app", return_value=True),
                patch.object(updater.sys, "executable", str(app / "PixivDesktopApp.exe")),
                patch.object(updater, "_PENDING_RELAUNCH_SCRIPT", None),
            ):
                summary, req_changed = updater.apply_update_zip(zip_path, log_cb=logs.append)
                pending_script = updater._PENDING_RELAUNCH_SCRIPT

            self.assertFalse(req_changed)
            self.assertEqual(summary["method"], "exe_replace")
            self.assertEqual(summary["new_version"], "2.0.0")
            self.assertEqual(summary["to_version"], "2.0.0")
            self.assertEqual(summary["pending_exe"], str((app / "PixivDesktopApp.exe").resolve()))

            # Running exe / _internal were not touched directly.
            self.assertEqual((app / "PixivDesktopApp.exe").read_bytes(), b"old-exe")
            self.assertEqual((app / "_internal" / "old.dll").read_bytes(), b"old-dll")
            self.assertFalse((app / "_internal" / "new.dll").exists())

            # Runtime was extracted and staged for replacement after exit.
            self.assertEqual(
                (updates_dir / "pending_app" / "PixivDesktopApp.exe").read_bytes(), b"new-exe"
            )
            self.assertTrue((updates_dir / "pending_app" / "_internal" / "new.dll").is_file())
            self.assertEqual(pending_script, updates_dir / "apply_update.cmd")
            script_text = (updates_dir / "apply_update.cmd").read_text(encoding="utf-8")
            self.assertIn("chcp 65001", script_text)
            self.assertIn(str(app), script_text)
            self.assertIn("TRIES", script_text)

            # Source files are updated atomically.
            self.assertEqual((app / "app.py").read_text(encoding="utf-8"), "NEW")
            self.assertIn('2.0.0', (app / "version.py").read_text(encoding="utf-8"))

            backup_dir = Path(summary["backup_dir"])
            self.assertEqual((backup_dir / "PixivDesktopApp.exe").read_bytes(), b"old-exe")
            self.assertTrue((backup_dir / "_internal" / "old.dll").is_file())
            manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["method"], "exe_replace")
            self.assertTrue(manifest["runtime_backup"])
            self.assertIn("PixivDesktopApp.exe", manifest["updated_files"])
            self.assertIn("_internal/old.dll", manifest["updated_files"])
            self.assertIn("app.py", manifest["updated_files"])

            # Applied zip moved out of updates/ so it is not offered again.
            self.assertFalse(zip_path.exists())
            self.assertTrue(any((backups_dir / "applied_zips").glob("*PixivDesktopApp_v2.0.0.zip")))

    def test_source_mode_update_skips_runtime_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            updates_dir = root / "updates"
            backups_dir = root / "backups"
            app.mkdir()
            updates_dir.mkdir()
            backups_dir.mkdir()
            (app / "app.py").write_text("OLD", encoding="utf-8")
            (app / "version.py").write_text('APP_VERSION = "1.0.0"\n', encoding="utf-8")
            zip_path = updates_dir / "patch.zip"
            _write_zip(
                zip_path,
                {
                    "PixivDesktopApp/app.py": "NEW",
                    "PixivDesktopApp/version.py": 'APP_VERSION = "1.0.1"\n',
                    "PixivDesktopApp/PixivDesktopApp.exe": b"exe",
                    "PixivDesktopApp/_internal/x.dll": b"dll",
                },
            )
            with (
                patch.object(updater, "APP_DIR", app),
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "BACKUPS_DIR", backups_dir),
                patch.object(updater, "is_frozen_app", return_value=False),
            ):
                summary, _req = updater.apply_update_zip(zip_path)

            self.assertEqual((app / "app.py").read_text(encoding="utf-8"), "NEW")
            self.assertFalse((app / "PixivDesktopApp.exe").exists())
            self.assertFalse((app / "_internal").exists())
            self.assertEqual(summary["method"], "direct")
            self.assertEqual(summary["skipped_count"], 2)

    def test_frozen_update_rejects_source_only_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            updates_dir = root / "updates"
            backups_dir = root / "backups"
            app.mkdir()
            updates_dir.mkdir()
            backups_dir.mkdir()
            (app / "app.py").write_text("OLD", encoding="utf-8")
            zip_path = updates_dir / "source-only.zip"
            _write_zip(zip_path, {"PixivDesktopApp/app.py": "NEW"})
            with (
                patch.object(updater, "APP_DIR", app),
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "BACKUPS_DIR", backups_dir),
                patch.object(updater, "is_frozen_app", return_value=True),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    updater.apply_update_zip(zip_path)
            self.assertIn("不包含可执行文件", str(ctx.exception))
            self.assertEqual((app / "app.py").read_text(encoding="utf-8"), "OLD")
            self.assertEqual(list(backups_dir.glob("backup_*")), [])

    def test_frozen_rollback_from_backup_stages_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            updates_dir = root / "updates"
            backups_dir = root / "backups"
            app.mkdir()
            updates_dir.mkdir()
            backups_dir.mkdir()
            (app / "PixivDesktopApp.exe").write_bytes(b"new-exe")
            (app / "_internal").mkdir()
            (app / "_internal" / "new.dll").write_bytes(b"new-dll")
            (app / "_internal" / "extra.dll").write_bytes(b"extra")
            (app / "version.py").write_text('APP_VERSION = "2.0.0"\n', encoding="utf-8")
            (app / "app.py").write_text("NEW", encoding="utf-8")

            backup_dir = backups_dir / "backup_20260101_000000"
            (backup_dir / "_internal").mkdir(parents=True)
            (backup_dir / "PixivDesktopApp.exe").write_bytes(b"old-exe")
            (backup_dir / "_internal" / "old.dll").write_bytes(b"old-dll")
            (backup_dir / "version.py").write_text('APP_VERSION = "1.0.0"\n', encoding="utf-8")
            (backup_dir / "app.py").write_text("OLD", encoding="utf-8")
            (backup_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "kind": "update",
                        "from_version": "1.0.0",
                        "to_version": "2.0.0",
                        "updated_files": [
                            "PixivDesktopApp.exe",
                            "_internal/old.dll",
                            "version.py",
                            "app.py",
                        ],
                        "created_files": [],
                    }
                ),
                encoding="utf-8",
            )
            logs = []
            with (
                patch.object(updater, "APP_DIR", app),
                patch.object(updater, "UPDATES_DIR", updates_dir),
                patch.object(updater, "BACKUPS_DIR", backups_dir),
                patch.object(updater, "is_frozen_app", return_value=True),
                patch.object(updater.sys, "executable", str(app / "PixivDesktopApp.exe")),
                patch.object(updater, "_PENDING_RELAUNCH_SCRIPT", None),
            ):
                summary = updater.rollback_from_backup(backup_dir, log_cb=logs.append)

            self.assertEqual(summary["method"], "exe_replace")
            self.assertEqual(
                summary["pending_exe"], str((app / "PixivDesktopApp.exe").resolve())
            )
            self.assertGreaterEqual(summary["restored_count"], 2)

            # Running exe unchanged until restart; old runtime is staged.
            self.assertEqual((app / "PixivDesktopApp.exe").read_bytes(), b"new-exe")
            self.assertTrue((app / "_internal" / "new.dll").is_file())
            self.assertEqual(
                (updates_dir / "pending_app" / "PixivDesktopApp.exe").read_bytes(), b"old-exe"
            )
            self.assertTrue((updates_dir / "pending_app" / "_internal" / "old.dll").is_file())
            self.assertFalse((updates_dir / "pending_app" / "_internal" / "new.dll").exists())
            self.assertTrue((updates_dir / "apply_update.cmd").is_file())

            self.assertEqual((app / "app.py").read_text(encoding="utf-8"), "OLD")
            self.assertIn('1.0.0', (app / "version.py").read_text(encoding="utf-8"))

            # pre_rollback snapshot contains the current runtime so rollback is reversible.
            pre_dir = Path(summary["pre_rollback_backup"])
            self.assertEqual((pre_dir / "PixivDesktopApp.exe").read_bytes(), b"new-exe")
            self.assertTrue((pre_dir / "_internal" / "new.dll").is_file())
            self.assertTrue((pre_dir / "_internal" / "extra.dll").is_file())
            pre_manifest = json.loads((pre_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(pre_manifest["runtime_backup"])
            self.assertIn("PixivDesktopApp.exe", pre_manifest["updated_files"])
            self.assertIn("_internal/new.dll", pre_manifest["updated_files"])


class RollbackToolNetworkTests(unittest.TestCase):
    def test_rollback_tool_falls_back_to_web_and_parses_release(self):
        def fake_get_text(url, proxy="", timeout=15, headers=None, method="GET"):
            if url.endswith("/releases.atom"):
                return ATOM_XML, url
            if "/releases/expanded_assets/v1.22.0" in url:
                return (
                    '<a href="/o/r/releases/download/v1.22.0/'
                    'PixivDesktopApp_v1.22.0.zip">zip</a>'
                ), url
            raise AssertionError(f"unexpected URL: {url}")

        with (
            patch.object(rollback_tool, "read_version_file", return_value="1.22.2"),
            patch.object(
                rollback_tool,
                "_http_get_json",
                side_effect=rollback_tool._GitHubRateLimitError("API rate limit"),
            ),
            patch.object(rollback_tool, "_http_get_text", side_effect=fake_get_text),
            patch.object(rollback_tool, "_has_bundled_exe", return_value=True),
        ):
            releases = rollback_tool.list_github_releases(repo="o/r")

        self.assertEqual([r["tag_name"] for r in releases], ["v1.22.0"])
        self.assertTrue(releases[0]["has_asset"])
        self.assertTrue(releases[0]["download_url"].endswith("PixivDesktopApp_v1.22.0.zip"))
        self.assertIn("旧版本说明", releases[0]["notes"])

    def test_rollback_tool_reports_not_found_when_both_channels_404(self):
        with (
            patch.object(rollback_tool, "read_version_file", return_value="1.22.2"),
            patch.object(
                rollback_tool,
                "_http_get_json",
                side_effect=rollback_tool._GitHubNotFoundError("404"),
            ),
            patch.object(
                rollback_tool,
                "_http_get_text",
                side_effect=rollback_tool._GitHubNotFoundError("404"),
            ),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                rollback_tool.list_github_releases(repo="o/r")
        self.assertIn("未在 GitHub 仓库 o/r 找到任何 Release", str(ctx.exception))

    def test_rollback_tool_download_retries_and_cleans_partial(self):
        class UrlResponse:
            def __init__(self):
                self.headers = {"content-length": "5"}
                self.parts = [b"ab", b"cde"]

            def read(self, _size=65536):
                return self.parts.pop(0) if self.parts else b""

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeOpener:
            def __init__(self):
                self.calls = 0

            def open(self, req, timeout=60):
                self.calls += 1
                if self.calls == 1:
                    raise urllib.error.HTTPError(
                        req.full_url,
                        500,
                        "temporary error",
                        {"Retry-After": "0"},
                        io.BytesIO(b"error"),
                    )
                return UrlResponse()

        opener = FakeOpener()
        with tempfile.TemporaryDirectory() as tmp:
            updates_dir = Path(tmp)
            with (
                patch.object(rollback_tool, "UPDATES_DIR", updates_dir),
                patch.object(rollback_tool, "_opener", return_value=opener),
                patch.object(rollback_tool.time, "sleep", lambda _seconds: None),
            ):
                path = rollback_tool.download_file(
                    "https://github.com/o/r/releases/download/v1/x.zip", "x.zip"
                )
            self.assertEqual(path.read_bytes(), b"abcde")
            self.assertFalse(path.with_name("x.zip.part").exists())
        self.assertEqual(opener.calls, 2)


if __name__ == "__main__":
    unittest.main()
