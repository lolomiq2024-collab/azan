import unittest

from tools.batch_extract import (
    duplicate_stream_keys,
    duplicate_stream_owner,
    pick_best_nonduplicate_stream,
    stream_identity,
)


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
        self.url_a = "https://cdn.example.test/hls/master.m3u8?vid=ep-2&signature=first"
        self.url_a_signed_again = "https://cdn.example.test/hls/master.m3u8?vid=ep-2&signature=second"

    def test_stream_identity_ignores_known_signature_but_keeps_video_id(self):
        self.assertEqual(stream_identity(self.url_a), stream_identity(self.url_a_signed_again))
        another_episode = "https://cdn.example.test/hls/master.m3u8?vid=ep-3&signature=first"
        self.assertNotEqual(stream_identity(self.url_a), stream_identity(another_episode))

    def test_hls_signature_timestamps_are_ignored_but_v_is_preserved(self):
        old = "https://cdn.example.test/master.m3u8?t=old&s=100&e=7200&v=575164&i=0.0&sp=350"
        refreshed = "https://cdn.example.test/master.m3u8?t=new&s=200&e=7200&v=575164&i=0.0&sp=350"
        next_episode = "https://cdn.example.test/master.m3u8?t=new&s=200&e=7200&v=577076&i=0.0&sp=350"
        self.assertEqual(stream_identity(old), stream_identity(refreshed))
        self.assertNotEqual(stream_identity(old), stream_identity(next_episode))

    def test_path_case_is_preserved_in_stream_identity(self):
        upper = "https://cdn.example.test/HLS/Episode2/master.m3u8"
        lower = "https://cdn.example.test/hls/episode2/master.m3u8"
        self.assertNotEqual(stream_identity(upper), stream_identity(lower))

    def test_same_path_for_distinct_episode_pages_is_a_duplicate(self):
        entries = {
            self.e2["key"]: {**self.e2, "direct_url": self.url_a},
            self.e3["key"]: {**self.e3, "direct_url": self.url_a_signed_again},
        }
        self.assertEqual(
            duplicate_stream_keys([self.e2, self.e3], entries),
            {self.e2["key"], self.e3["key"]},
        )

    def test_different_video_ids_on_same_path_are_not_duplicates(self):
        e3_url = "https://cdn.example.test/hls/master.m3u8?vid=ep-3&signature=second"
        entries = {
            self.e2["key"]: {**self.e2, "direct_url": self.url_a},
            self.e3["key"]: {**self.e3, "direct_url": e3_url},
        }
        self.assertEqual(duplicate_stream_keys([self.e2, self.e3], entries), set())

    def test_unique_server_alternative_is_chosen_when_first_candidate_duplicates(self):
        duplicate = {"url": self.url_a_signed_again, "format": "m3u8"}
        alternative = {
            "url": "https://other-cdn.example.test/hls/episode-3/master.m3u8?vid=ep-3",
            "format": "m3u8",
        }
        entries = {self.e2["key"]: {**self.e2, "direct_url": self.url_a}}
        chosen = pick_best_nonduplicate_stream(
            [duplicate, alternative], self.e3, entries,
            {self.e2["key"]: self.e2, self.e3["key"]: self.e3},
            active_keys=set(), updated_keys=set(),
        )
        self.assertEqual(chosen, alternative)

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
