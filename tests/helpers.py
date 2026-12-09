import shutil
import tempfile
import unittest
from pathlib import Path

import downfry.config as cfg


class IsolatedConfigTestCase(unittest.TestCase):
    """Aísla config, historial y archive_titles en un directorio temporal por test."""

    def setUp(self):
        self._test_temp_dir = Path(tempfile.mkdtemp())
        self._orig_cfg_file = cfg.CONFIG_FILE
        self._orig_cfg_bak = cfg.CONFIG_FILE_BAK
        self._orig_cfg_dict = dict(cfg.config_manager.config)
        self._orig_hist_file = cfg.HISTORY_FILE
        self._orig_hist_bak = cfg.HISTORY_FILE_BAK
        self._orig_hist_list = list(cfg.history_manager.history)
        self._orig_archive_titles_file = cfg.ARCHIVE_TITLES_FILE
        self._orig_archive_titles_cache = cfg._archive_titles_cache
        self._orig_cached_archive_file = cfg._cached_archive_file

        cfg.CONFIG_FILE = self._test_temp_dir / "test_config.json"
        cfg.CONFIG_FILE_BAK = self._test_temp_dir / "test_config.json.bak"
        cfg.config_manager.config = dict(cfg.DEFAULT_CONFIG)
        cfg.HISTORY_FILE = self._test_temp_dir / "test_history.json"
        cfg.HISTORY_FILE_BAK = self._test_temp_dir / "test_history.json.bak"
        cfg.history_manager.history = []
        cfg.ARCHIVE_TITLES_FILE = self._test_temp_dir / "test_archive_titles.json"
        cfg._archive_titles_cache = None
        cfg._cached_archive_file = None

    def tearDown(self):
        cfg.CONFIG_FILE = self._orig_cfg_file
        cfg.CONFIG_FILE_BAK = self._orig_cfg_bak
        cfg.config_manager.config = self._orig_cfg_dict
        cfg.HISTORY_FILE = self._orig_hist_file
        cfg.HISTORY_FILE_BAK = self._orig_hist_bak
        cfg.history_manager.history = self._orig_hist_list
        cfg.ARCHIVE_TITLES_FILE = self._orig_archive_titles_file
        cfg._archive_titles_cache = self._orig_archive_titles_cache
        cfg._cached_archive_file = self._orig_cached_archive_file
        shutil.rmtree(self._test_temp_dir, ignore_errors=True)
