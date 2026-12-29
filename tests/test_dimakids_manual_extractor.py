import unittest
from unittest.mock import Mock, patch

from scripts.sync_episodes_manual import generic_scrape_episodes


class DimaKidsSeriesIdMatchingTests(unittest.TestCase):
    def test_series_page_and_episode_pages_may_have_different_slugs(self):
        episode_links = "".join(
            (
                f'<a href="al7ot-alabid-1420635346-{18391 + n}.html#sets" '
                f'title="الحوت الأبيض الحلقة {n}">'
                f'<div class="episode-item" data-episode-id="{18391 + n}" '
                f'data-series-id="1420635346">الحلقة {n}</div></a>'
            )
            for n in range(1, 27)
        )
        html = (
            "<html><head><title>الحوت الأبيض</title></head><body>"
            '<div class="episodes-section"><h2>جميع الحلقات</h2>'
            f'<div class="episodes-grid">{episode_links}</div></div>'
            '<a href="another-show-1420635347-18392.html#sets" '
            'title="مسلسل آخر الحلقة 1">الحلقة 1</a>'
            "</body></html>"
        )
        proxy_response = Mock(
            status_code=200,
            json=Mock(return_value={
                "ok": True,
                "page_url": "https://www.dimakids.com/serie-1420635346-anime-streaming.html",
                "html": html,
            }),
        )
        with patch("requests.get", return_value=proxy_response):
            episodes = generic_scrape_episodes(
                "https://www.dimakids.com/serie-1420635346-anime-streaming.html",
                "الحوت الأبيض",
                1,
                "24:00",
            )

        self.assertEqual([ep["episode_number"] for ep in episodes], list(range(1, 27)))
        self.assertTrue(all(
            "al7ot-alabid-1420635346-" in ep["page_url"] for ep in episodes
        ))
        self.assertTrue(all(
            ep["page_url"].startswith("https://www.dimakids.com/") for ep in episodes
        ))

    def test_does_not_accept_episode_links_from_another_series_id(self):
        html = (
            "<html><body><div class='episodes-grid'>"
            '<a href="another-show-1420635347-18392.html" title="الحلقة 1">الحلقة 1</a>'
            '<a href="another-show-1420635347-18393.html" title="الحلقة 2">الحلقة 2</a>'
            '<a href="another-show-1420635347-18394.html" title="الحلقة 3">الحلقة 3</a>'
            "</div></body></html>"
        )
        proxy_response = Mock(
            status_code=200,
            json=Mock(return_value={
                "ok": True,
                "page_url": "https://www.dimakids.com/serie-1420635346-anime-streaming.html",
                "html": html,
            }),
        )
        with patch("requests.get", return_value=proxy_response):
            with self.assertRaises(Exception):
                generic_scrape_episodes(
                    "https://www.dimakids.com/serie-1420635346-anime-streaming.html",
                    "الحوت الأبيض",
                    1,
                    "24:00",
                )


if __name__ == "__main__":
    unittest.main()
