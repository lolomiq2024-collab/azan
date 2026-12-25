import unittest
from unittest.mock import patch

from tools import batch_extract


class FakeResponse:
    status = 429
    url = "https://source.example/embed"


class FakeContext:
    def __init__(self):
        self.listeners = {}
        self.created_pages = 0

    def on(self, event, callback):
        self.listeners[event] = callback

    def remove_listener(self, event, callback):
        if self.listeners.get(event) is callback:
            del self.listeners[event]

    def new_page(self):
        self.created_pages += 1
        raise AssertionError("No page navigation should follow HTTP 429")


class BrowserRateLimitTests(unittest.TestCase):
    def test_429_during_url_resolution_aborts_before_page_navigation(self):
        context = FakeContext()

        def resolve_and_emit_429(*args, **kwargs):
            context.listeners["response"](FakeResponse())
            return "https://source.example/watch"

        with patch.object(
            batch_extract, "resolve_watch_url_in_context",
            side_effect=resolve_and_emit_429,
        ):
            with self.assertRaises(batch_extract.BrowserRateLimitError):
                batch_extract.extract_with_shared_browser(
                    context, "https://source.example/episode"
                )

        self.assertEqual(context.created_pages, 0)
        self.assertNotIn("response", context.listeners)
        self.assertNotIn("request", context.listeners)


if __name__ == "__main__":
    unittest.main()
