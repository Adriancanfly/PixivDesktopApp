import os
import tempfile
import unittest
from pathlib import Path

from config import Config


class ConfigRegressionTests(unittest.TestCase):
    def test_new_defaults(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            cfg = Config(tmp / "config.json")
            self.assertTrue(cfg.get("auto_skip_exact_duplicates"))
            self.assertEqual(cfg.get("dedup_phash_threshold"), 8)
            self.assertEqual(cfg.get("local_source_filter"), "all")
            cfg.set("auto_skip_exact_duplicates", False)
            self.assertFalse(
                Config(tmp / "config.json").get("auto_skip_exact_duplicates")
            )


class SettingsDedupSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            cls.QApplication = None
            return
        cls.QApplication = QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_checkbox_initializes_and_saves(self):
        if self.QApplication is None:
            self.skipTest("PySide6 is not installed")

        from providers import create_default_registry
        from ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            cfg = Config(tmp / "config.json")
            cfg.set("download_dir", str(tmp / "downloads"))
            cfg.set("cache_dir", str(tmp / "cache"))
            cfg.set("auto_skip_exact_duplicates", False)
            registry = create_default_registry(config=cfg, proxy="")
            dialog = SettingsDialog(cfg, registry)
            try:
                self.assertFalse(dialog.auto_skip_dupes_cb.isChecked())
                dialog.auto_skip_dupes_cb.setChecked(True)
                dialog._save()
                self.assertTrue(
                    Config(tmp / "config.json").get("auto_skip_exact_duplicates")
                )
            finally:
                dialog.close()
                dialog.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
