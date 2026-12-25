import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from scripts import sync_episodes


class MultiSeasonMainTrial(unittest.TestCase):
    def test_every_season_is_scanned_but_top_chef_only_season_ten(self):
        catalog = [
            {
                "type": "tv",
                "tmdb": 302063,
                "title": "مسلسل متعدد المواسم",
                "series_page_url": "https://example.test/series",
                "seasons": [
                    {
                        "season_number": 1,
                        "episodes": [
                            {
                                "episode_number": 5,
                                "page_url": "https://example.test/episode-5/",
                                "duration": "42:00",
                            }
                        ],
                    },
                    {"season_number": 2, "episodes": []},
                ],
            },
            {
                "type": "tv",
                "tmdb": 202897,
                "title": "عمر بن الخطاب",
                "series_page_url": "https://example.test/omar",
                "seasons": [
                    {"season_number": 1, "episodes": []},
                    {"season_number": 2, "episodes": []},
                ],
            },
            {
                "type": "tv",
                "tmdb": 76456,
                "title": "برنامج توب شيف",
                "series_page_url": "https://example.test/top-chef",
                "seasons": [
                    {"season_number": 4, "episodes": []},
                    {"season_number": 9, "episodes": []},
                    {"season_number": 10, "episodes": []},
                ],
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "series_list.json"
            backup_path = Path(tmp) / "series_list.backup.json"
            data_path.write_text(
                json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
            )
            calls = []

            def record_scrape(url, title, season_num, duration, **kwargs):
                calls.append((title, season_num, kwargs.get("episode_offset")))
                return []

            with ExitStack() as stack:
                stack.enter_context(patch.object(sync_episodes, "DATA_FILE", data_path))
                stack.enter_context(patch.object(sync_episodes, "BACKUP_FILE", backup_path))
                stack.enter_context(patch.object(sync_episodes, "DRY_RUN", True))
                stack.enter_context(patch.object(sync_episodes, "scrape_episodes", side_effect=record_scrape))
                stack.enter_context(patch.object(sync_episodes, "write_new_episode_keys"))
                sync_episodes.main()

            self.assertEqual(
                calls,
                [
                    ("مسلسل متعدد المواسم", 1, 0),
                    ("مسلسل متعدد المواسم", 2, 5),
                    ("عمر بن الخطاب", 2, 0),
                    ("برنامج توب شيف", 10, 0),
                ],
            )
            self.assertFalse(backup_path.exists())


if __name__ == "__main__":
    unittest.main()
