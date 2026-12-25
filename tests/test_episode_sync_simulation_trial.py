import copy
import json
import unittest
from pathlib import Path

from scripts.sync_episodes import get_new_episodes

FIXTURE = Path("tests/fixtures/episode_sync_addition_trial.json")

EXPECTED = {
    "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
    "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
    "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
}


class IsolatedEpisodeSyncSimulationTrial(unittest.TestCase):
    def test_sync_adds_discovered_pages_once_and_is_idempotent(self):
        original_bytes = FIXTURE.read_bytes()
        completed_fixture = json.loads(original_bytes)
        simulated_data = copy.deepcopy(completed_fixture)

        discovered_by_title = {}
        for series in simulated_data:
            title = series["title"]
            number, url = EXPECTED[title]
            season = series["seasons"][-1]
            baseline = [
                ep for ep in season["episodes"]
                if ep["episode_number"] != number and ep["page_url"] != url
            ]
            season["episodes"] = baseline
            discovered_by_title[title] = {
                "episode_number": number,
                "title": f"{title} - الموسم {season['season_number']} - الحلقة {number}",
                "duration": baseline[-1].get("duration", "42:00") if baseline else "42:00",
                "page_url": url,
            }

        # First synchronization pass: all three discoveries are appended.
        first_pass_added = 0
        for series in simulated_data:
            episodes = series["seasons"][-1]["episodes"]
            existing_numbers = {ep["episode_number"] for ep in episodes}
            existing_urls = {ep["page_url"] for ep in episodes}
            new_items = get_new_episodes(
                [discovered_by_title[series["title"]]],
                existing_numbers,
                existing_urls,
            )
            episodes.extend(new_items)
            episodes.sort(key=lambda ep: ep["episode_number"])
            first_pass_added += len(new_items)

        self.assertEqual(first_pass_added, 3)

        # Second pass: the same discoveries must not be appended again.
        second_pass_added = 0
        for series in simulated_data:
            episodes = series["seasons"][-1]["episodes"]
            existing_numbers = {ep["episode_number"] for ep in episodes}
            existing_urls = {ep["page_url"] for ep in episodes}
            new_items = get_new_episodes(
                [discovered_by_title[series["title"]]],
                existing_numbers,
                existing_urls,
            )
            episodes.extend(new_items)
            second_pass_added += len(new_items)

        self.assertEqual(second_pass_added, 0)

        for series in simulated_data:
            episodes = series["seasons"][-1]["episodes"]
            numbers = [ep["episode_number"] for ep in episodes]
            urls = [ep["page_url"] for ep in episodes]
            expected_number, expected_url = EXPECTED[series["title"]]
            self.assertEqual(numbers, sorted(numbers))
            self.assertEqual(len(numbers), len(set(numbers)))
            self.assertEqual(len(urls), len(set(urls)))
            self.assertEqual(numbers.count(expected_number), 1)
            self.assertEqual(urls.count(expected_url), 1)
            self.assertTrue(all(
                not any(key in ep for key in ("url", "video_url", "stream_url", "direct_url"))
                for ep in episodes
            ))

        # The source fixture is read-only; this trial never writes production data.
        self.assertEqual(FIXTURE.read_bytes(), original_bytes)
        json.loads(json.dumps(simulated_data, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
