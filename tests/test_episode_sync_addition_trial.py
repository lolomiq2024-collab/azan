import json
import unittest
from pathlib import Path

FIXTURE = Path("tests/fixtures/episode_sync_addition_trial.json")

class IsolatedEpisodeAdditionTrial(unittest.TestCase):
    def test_three_new_episodes_are_appended_without_duplicates(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        expected = {
            "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
            "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
            "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
        }
        self.assertEqual({x["title"] for x in data}, set(expected))
        for series in data:
            season = series["seasons"][-1]
            nums = [ep["episode_number"] for ep in season["episodes"]]
            urls = [ep["page_url"] for ep in season["episodes"]]
            self.assertEqual(len(nums), len(set(nums)))
            self.assertEqual(len(urls), len(set(urls)))
            self.assertEqual(nums, sorted(nums))
            number, url = expected[series["title"]]
            matches = [ep for ep in season["episodes"] if ep["episode_number"] == number]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["page_url"], url)
            self.assertTrue(matches[0]["title"].endswith(f"الحلقة {number}"))
            self.assertTrue(matches[0]["duration"])

if __name__ == "__main__":
    unittest.main()

# CI trigger after workflow registration on the default branch.
