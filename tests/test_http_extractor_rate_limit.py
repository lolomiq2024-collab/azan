import urllib.error
import unittest
from unittest.mock import patch

from tools import http_extractor


class HttpRateLimitTests(unittest.TestCase):
    def test_fetch_html_raises_immediately_on_429(self):
        error = urllib.error.HTTPError(
            "https://source.example/episode",
            429,
            "Too Many Requests",
            hdrs={},
            fp=None,
        )
        with patch.object(http_extractor.urllib.request, "urlopen", side_effect=error) as request:
            with self.assertRaises(http_extractor.HTTPRateLimitError):
                http_extractor.fetch_html("https://source.example/episode")
        request.assert_called_once()

    def test_generic_extraction_does_not_continue_after_429(self):
        error = urllib.error.HTTPError(
            "https://source.example/episode",
            429,
            "Too Many Requests",
            hdrs={},
            fp=None,
        )
        with patch.object(http_extractor.urllib.request, "urlopen", side_effect=error) as request:
            with self.assertRaises(http_extractor.HTTPRateLimitError):
                http_extractor.extract_http("https://source.example/episode")
        request.assert_called_once()

    def test_non_429_http_error_remains_a_normal_fetch_result(self):
        error = urllib.error.HTTPError(
            "https://source.example/episode",
            503,
            "Service Unavailable",
            hdrs={},
            fp=None,
        )
        with patch.object(http_extractor.urllib.request, "urlopen", side_effect=error):
            status, final_url, html = http_extractor.fetch_html("https://source.example/episode")
        self.assertEqual(status, 503)
        self.assertEqual(final_url, "https://source.example/episode")
        self.assertEqual(html, "")


if __name__ == "__main__":
    unittest.main()
