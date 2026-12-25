import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import sync_episodes

FIXTURE = Path("tests/fixtures/episode_sync_full_catalog_trial.json")
ADDITIONS = {
    "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
    "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
    "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
}


def baseline_catalog():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for series in data:
        expected = ADDITIONS.get(series["title"])
        if not expected:
            continue
        number, url = expected
        for season in series.get("seasons", []):
            season["episodes"] = [
                ep for ep in season.get("episodes", [])
                if ep.get("episode_number") != number and ep.get("page_url") != url
            ]
    return data


def discoveries_for(series_url, series_title, *args, **kwargs):
    expected = ADDITIONS.get(series_title)
    if not expected:
        return []
    number, url = expected
    return [{
        "episode_number": number,
        "title": f"{series_title} - الموسم 1 - الحلقة {number}",
        "duration": "42:00",
        "page_url": url,
    }]


class FullSyncMainIntegrationTrial(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.data_path = root / "series_list.json"
        self.backup_path = root / "series_list.backup.json"
        self.original = baseline_catalog()
        self.original_bytes = (json.dumps(
            self.original, ensure_ascii=False, indent=2
        ) + "\n").encode("utf-8")
        self.data_path.write_bytes(self.original_bytes)

    def run_main(self, dry_run):
        with patch.object(sync_episodes, "DATA_FILE", self.data_path), \
             patch.object(sync_episodes, "BACKUP_FILE", self.backup_path), \
             patch.object(sync_episodes, "DRY_RUN", dry_run), \
             patch.object(sync_episodes, "scrape_episodes", side_effect=discoveries_for), \
             patch.object(sync_episodes, "write_new_episode_keys"):
            sync_episodes.main()

    def test_dry_run_never_writes_data_or_backup(self):
        self.run_main(dry_run=True)
        self.assertEqual(self.data_path.read_bytes(), self.original_bytes)
        self.assertFalse(self.backup_path.exists())

    def test_real_sync_saves_three_once_and_creates_backup(self):
        self.run_main(dry_run=False)
        first_bytes = self.data_path.read_bytes()
        self.assertEqual(self.backup_path.read_bytes(), self.original_bytes)

        saved = json.loads(first_bytes.decode("utf-8"))
        self.assertEqual(len(saved), 22)
        total = sum(
            len(season.get("episodes", []))
            for series in saved
            for season in series.get("seasons", [])
        )
        self.assertEqual(total, 866)

        for title, (number, url) in ADDITIONS.items():
            series = next(item for item in saved if item["title"] == title)
            episodes = series["seasons"][-1]["episodes"]
            self.assertEqual(sum(ep["episode_number"] == number for ep in episodes), 1)
            self.assertEqual(sum(ep["page_url"] == url for ep in episodes), 1)

        # A second complete pass must be idempotent and must not rewrite the file.
        self.run_main(dry_run=False)
        self.assertEqual(self.data_path.read_bytes(), first_bytes)


if __name__ == "__main__":
    unittest.main()
