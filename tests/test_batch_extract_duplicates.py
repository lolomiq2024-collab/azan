import unittest

from tools.batch_extract import duplicate_stream_keys, duplicate_stream_owner, stream_identity


class DuplicateStreamTests(unittest.TestCase):
    def setUp(self):
        self.e2 = {
            "key": "tv_311859_s1_e2",
            "type": "tv",
            "series_id": "311859",
            "season": 1,
            "episode": 2,
            "page_url": "https://mycimanews.online/watch.php?vid=aad2e8326",
        }
        self.e3 = {
            **self.e2,
            "key": "tv_311859_s1_e3",
            "episode": 3,
            "page_url": "https://mycimanews.online/watch.php?vid=ebe591be2",
        }
        self.url_a = "https://cdn.example.test/hls/ep-2/master.m3u8?token=first"
        self.url_a_signed_again = "https://cdn.example.test/hls/ep-2/master.m3u8?token=second"

    def test_stream_identity_ignores_temporary_query(self):
        self.assertEqual(stream_identity(self.url_a), stream_identity(self.url_a_signed_again))

    def test_same_path_for_distinct_episode_pages_is_a_duplicate(self):
        entries = {
            self.e2["key"]: {**self.e2, "direct_url": self.url_a},
            self.e3["key"]: {**self.e3, "direct_url": self.url_a_signed_again},
        }
        self.assertEqual(
            duplicate_stream_keys([self.e2, self.e3], entries),
            {self.e2["key"], self.e3["key"]},
        )

    def test_different_series_or_source_host_are_not_collisions(self):
        other_series = {**self.e3, "key": "tv_999_s1_e3", "series_id": "999"}
        other_source = {
            **self.e3,
            "key": "tv_311859_s1_e3_alt",
            "page_url": "https://other-source.example/watch.php?vid=ebe591be2",
        }
        entries = {
            self.e2["key"]: {**self.e2, "direct_url": self.url_a},
            other_series["key"]: {**other_series, "direct_url": self.url_a},
            other_source["key"]: {**other_source, "direct_url": self.url_a},
        }
        self.assertEqual(duplicate_stream_keys([self.e2, other_series, other_source], entries), set())

    def test_collision_check_ignores_stale_pending_result_until_refreshed(self):
        entries = {self.e2["key"]: {**self.e2, "direct_url": self.url_a}}
        task_by_key = {self.e2["key"]: self.e2, self.e3["key"]: self.e3}
        self.assertIsNone(
            duplicate_stream_owner(
                self.e3, self.url_a_signed_again, entries, task_by_key,
                active_keys={self.e2["key"]}, updated_keys=set(),
            )
        )
        self.assertEqual(
            duplicate_stream_owner(
                self.e3, self.url_a_signed_again, entries, task_by_key,
                active_keys={self.e2["key"]}, updated_keys={self.e2["key"]},
            ),
            self.e2["key"],
        )


if __name__ == "__main__":
    unittest.main()
