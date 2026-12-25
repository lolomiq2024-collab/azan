import json
import unittest
from pathlib import Path

FIXTURE = Path("tests/fixtures/episode_sync_full_catalog_trial.json")
EXPECTED_SERIES_IDS = [
    "69977",
    "69391",
    "78555",
    "75720",
    "78548",
    "2b57be879",
    "203221bd5",
    "zqdao36nb",
    "5105",
    "detective-conan",
    "slam-dunk",
    "pokemon",
    "naruto",
    "161AB4A05",
    "my-hero-academia-sx",
    "340693",
    "340591",
    "337372",
    "344149",
    "278272",
    "311859",
    "202897"
]
EXPECTED_ADDITIONS = {
    "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
    "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
    "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
}

class FullCatalogEpisodeAdditionTrial(unittest.TestCase):
    def test_full_catalog_is_preserved_and_three_episodes_are_added(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 22)
        self.assertEqual({item["series_id"] for item in data}, set(EXPECTED_SERIES_IDS))
        self.assertEqual(len({item["series_id"] for item in data}), 22)

        total_episodes = sum(
            len(season.get("episodes", []))
            for series in data
            for season in series.get("seasons", [])
        )
        self.assertEqual(total_episodes, 866)  # 863 original + 3 additions

        for name, (number, url) in EXPECTED_ADDITIONS.items():
            series = next(item for item in data if item["title"] == name)
            season = next(s for s in series["seasons"] if s["season_number"] == 1)
            episodes = season["episodes"]
            numbers = [ep["episode_number"] for ep in episodes]
            urls = [ep["page_url"] for ep in episodes]
            self.assertEqual(numbers, sorted(numbers))
            self.assertEqual(len(numbers), len(set(numbers)))
            self.assertEqual(len(urls), len(set(urls)))
            matches = [ep for ep in episodes if ep["episode_number"] == number]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["page_url"], url)
            self.assertTrue(matches[0]["title"].endswith(f"الحلقة {number}"))
            self.assertTrue(matches[0].get("duration"))

if __name__ == "__main__":
    unittest.main()
