import json
import unittest
from urllib.request import Request, urlopen

TRIAL_DATA_URL = (
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/"
    "episode-sync-isolated-trial/tests/fixtures/episode_sync_addition_trial.json"
)
EXPECTED = {
    "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
    "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
    "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
}


class RemoteTrialDataSourceTest(unittest.TestCase):
    def test_public_trial_json_is_fetchable_and_contains_expected_episodes(self):
        request = Request(
            TRIAL_DATA_URL,
            headers={"User-Agent": "Azan-Isolated-Data-Source-Test/1.0"},
        )
        with urlopen(request, timeout=20) as response:
            self.assertEqual(response.status, 200)
            raw = response.read().decode("utf-8")

        data = json.loads(raw)
        self.assertIsInstance(data, list)

        by_title = {series["title"]: series for series in data}
        for title, (number, page_url) in EXPECTED.items():
            self.assertIn(title, by_title)
            episodes = [
                ep
                for season in by_title[title].get("seasons", [])
                for ep in season.get("episodes", [])
            ]
            matches = [
                ep for ep in episodes
                if ep.get("episode_number") == number
                and ep.get("page_url") == page_url
            ]
            self.assertEqual(len(matches), 1, title)

        # The trial endpoint contains page URLs only, never temporary stream URLs.
        for series in data:
            for season in series.get("seasons", []):
                for episode in season.get("episodes", []):
                    self.assertFalse(
                        any(key in episode for key in (
                            "url", "video_url", "stream_url", "direct_url"
                        ))
                    )


if __name__ == "__main__":
    unittest.main()
