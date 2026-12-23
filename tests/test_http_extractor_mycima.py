import unittest
from unittest.mock import patch

from tools import http_extractor


class MycimaExtractionTests(unittest.TestCase):
    def setUp(self):
        self.watch_url = "https://mycimanews.online/watch.php?vid=ebe591be2"
        self.embed_page = "https://mycimanews.online/embed.php?vid=ebe591be2"
        self.play_page = "https://mycimanews.online/play.php?vid=ebe591be2"
        self.embed_url = "https://mp4.okhd.site/embed-oz56mb1v6t34.html"
        self.stream = "https://cdn.example.test/master.m3u8?vid=episode-3&signature=abc"

    def run_extraction(self, play_html):
        calls = []

        def fake_fetch(url, referer="", timeout=15, max_bytes=2_000_000):
            calls.append((url, referer))
            if url == self.embed_page:
                return 200, self.embed_page, f'<iframe src="{self.embed_url}"></iframe>'
            if url == self.play_page:
                return 200, self.play_page, play_html
            if url == self.embed_url:
                return 200, self.embed_url, f'<script>var file="{self.stream}";</script>'
            return 0, url, ""

        out = {}
        with patch.object(http_extractor, "follow_meta_refresh", return_value=(200, self.watch_url, "<html></html>")):
            with patch.object(http_extractor, "fetch_html", side_effect=fake_fetch):
                http_extractor._extract_laroza_or_mycima(self.watch_url, out, timeout=7)
        return calls, out

    def test_play_page_uses_full_episode_referer_and_beats_embed_fallback(self):
        calls, out = self.run_extraction(f'<iframe src="{self.embed_url}"></iframe>')
        self.assertIn((self.embed_url, self.play_page), calls)
        self.assertNotIn((self.embed_url, self.embed_page), calls)
        self.assertIn(self.stream, out)
        self.assertEqual(out[self.stream]["referer"], self.embed_url)

    def test_embed_page_is_used_only_when_play_page_has_no_stream(self):
        calls, out = self.run_extraction("<html><body>No playable source</body></html>")
        self.assertIn((self.embed_url, self.embed_page), calls)
        self.assertIn(self.stream, out)


if __name__ == "__main__":
    unittest.main()
