import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/episode_sync_addition_trial.json"
APP_HTML = ROOT / "app/src/main/assets/index.html"
MAIN_ACTIVITY = ROOT / "app/src/main/java/com/loai/azanhome/MainActivity.java"
LINK_EXTRACTOR = ROOT / "app/src/main/java/com/loai/azanhome/LinkExtractor.java"
WORKER = ROOT / "cloudflare-worker/worker.js"


class EpisodeSyncPlaybackContractTrial(unittest.TestCase):
    def test_episode_page_url_is_the_app_playback_input(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        expected = {
            "البئر المظلم": (2, "https://kirmizi.cam/episode/karakuyu-2/"),
            "صيف جاف": (4, "https://kirmizi.cam/episode/susuz-yaz-4/"),
            "اشرف تيك": (2, "https://kirmizi.cam/episode/esref-tek-2/"),
        }

        self.assertEqual({item["title"] for item in data}, set(expected))
        for series in data:
            number, page_url = expected[series["title"]]
            episodes = [
                ep
                for season in series["seasons"]
                for ep in season["episodes"]
                if ep["episode_number"] == number
            ]
            self.assertEqual(len(episodes), 1)
            episode = episodes[0]
            self.assertEqual(episode["page_url"], page_url)
            self.assertTrue(episode["page_url"].startswith(("https://", "http://")))
            self.assertFalse(
                any(key in episode for key in ("url", "video_url", "stream_url", "direct_url"))
            )
            self.assertNotIn(".m3u8", json.dumps(episode, ensure_ascii=False))

    def test_android_ui_passes_page_url_to_native_series_player(self):
        html = APP_HTML.read_text(encoding="utf-8")
        activity = MAIN_ACTIVITY.read_text(encoding="utf-8")

        self.assertIn("e.page_url||''", html)
        self.assertIn("HomeBridge.playSeries(it.u,it.pt||it.t)", html)
        self.assertIn("public void playSeries(final String url, final String title)", activity)
        self.assertIn("playWithDirectFallback(url, title, SERIES_MAX_HEIGHT)", activity)
        self.assertIn("new LinkExtractor(this, root, pageUrl", activity)

    def test_native_extractor_uses_worker_response_contract(self):
        extractor = LINK_EXTRACTOR.read_text(encoding="utf-8")
        worker = WORKER.read_text(encoding="utf-8")

        self.assertIn("/extract", extractor)
        self.assertIn('"videos"', extractor)
        self.assertIn('video.optString("url", "")', extractor)
        self.assertIn('video.optString("referer", defaultRef)', extractor)
        self.assertIn('extractor: "http-worker"', worker)
        self.assertIn("videos,", worker)
        self.assertIn("ttl_seconds:", worker)

if __name__ == "__main__":
    unittest.main()
