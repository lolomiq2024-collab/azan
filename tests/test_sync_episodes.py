import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_file_location(
    "sync_episodes", ROOT / "scripts" / "sync_episodes.py"
)
sync_episodes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_episodes)

from tools.batch_extract import filter_tasks_by_keys


class FakeResponse:
    def __init__(self, text, url):
        self.text = text
        self.url = url
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"

    def raise_for_status(self):
        return None


class SyncEpisodeTests(unittest.TestCase):
    def test_cloudflare_429_stops_without_retrying_request(self):
        response = type(
            "RateLimitedResponse",
            (),
            {"status_code": 429, "headers": {"Retry-After": "60"}},
        )()
        with patch.object(sync_episodes.requests, "get", return_value=response) as mocked:
            with self.assertRaises(sync_episodes.CloudflareRateLimitError):
                sync_episodes.safe_get("https://example.test/series")
        mocked.assert_called_once()
    def scrape(self, url, series_id, season=1, offset=0, html="", final_url=None):
        response = FakeResponse(html, final_url or url)
        with patch.object(sync_episodes.requests, "get", return_value=response):
            return sync_episodes.scrape_episodes(
                url,
                "مسلسل اختبار",
                season,
                "42:00",
                series_id=series_id,
                episode_offset=offset,
            )

    def test_sync_scope_excludes_anime_completed_omar_and_unknown_titles(self):
        for series_id in ("30983", "42573", "60572", "46260", "65930", "202897", "999999"):
            self.assertFalse(sync_episodes.should_sync_series({
                "type": "tv", "tmdb": series_id,
            }))
        self.assertFalse(sync_episodes.should_sync_series({
            "type": "movie", "tmdb": "302063",
        }))

    def test_sync_scope_keeps_only_approved_arabic_turkish_and_arabic_programs(self):
        approved_ids = (
            "302063", "300388", "322280", "309328", "330784", "309165",
            "307825", "336153", "299984", "76456", "340693", "340591",
            "337372", "344149", "278272", "311859",
        )
        for series_id in approved_ids:
            self.assertTrue(sync_episodes.should_sync_series({
                "type": "tv", "tmdb": series_id,
            }))

    def test_seasons_are_ordered_by_season_number_not_json_position(self):
        seasons = [
            {"season_number": 10, "episodes": []},
            {"season_number": 1, "episodes": []},
            {"season_number": 2, "episodes": []},
        ]
        ordered = sync_episodes.ordered_seasons(seasons)
        self.assertEqual(
            [season["season_number"] for season in ordered],
            [1, 2, 10],
        )
        self.assertEqual(ordered[-1]["season_number"], 10)

    def test_previous_season_offset_uses_all_seasons_before_highest(self):
        seasons = [
            {"season_number": 2, "episodes": [
                {"episode_number": 1, "page_url": "https://example.test/episode-17/"},
            ]},
            {"season_number": 1, "episodes": [
                {"episode_number": 1, "page_url": "https://example.test/episode-1/"},
                {"episode_number": 16, "page_url": "https://example.test/episode-16/"},
            ]},
        ]
        ordered = sync_episodes.ordered_seasons(seasons)
        self.assertEqual(sync_episodes.previous_season_global_max(ordered), 16)

    def test_under_ground_global_episode_26_maps_to_s2e10(self):
        html = "".join(
            f'<a href="/clarus/yeralti-episode-{n}/">الحلقة {n}</a>'
            for n in range(1, 27)
        )
        episodes = self.scrape(
            "https://qeseh.net/yeni-show/yeralti-qovem/",
            "309328",
            season=2,
            offset=16,
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], list(range(1, 11)))
        self.assertEqual(episodes[-1]["page_url"], "https://qeseh.net/clarus/yeralti-episode-26/")
        self.assertEqual(episodes[-1]["title"], "مسلسل اختبار - الموسم 2 - الحلقة 10")

    def test_qeseh_slug_aliases_are_supported_and_promo_is_filtered(self):
        html = (
            '<a href="/clarus/tasak-bu-deniz-episode-41/">الحلقة 41</a>'
            '<a href="/clarus/tasacak-bu-deniz-episode-42/">الحلقة 42</a>'
            '<a href="/clarus/tasak-bu-deniz-episode-43-promo/">Promo الحلقة 43</a>'
            '<a href="/clarus/unrelated-show-episode-44/">الحلقة 44</a>'
        )
        episodes = self.scrape(
            "https://qeseh.net/yeni-show/tasacak-bu-deniz-mreku/",
            "302063",
            season=2,
            offset=40,
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2])
        self.assertTrue(episodes[0]["page_url"].endswith("episode-41/"))

    def test_laroza_uses_matching_season_and_final_redirect_base(self):
        html = (
            '<section class="ls-season-panel" data-season="1">'
            '<a href="video.php?vid=old">الحلقة 55</a></section>'
            '<section class="ls-season-panel" data-season="2">'
            '<a href="video.php?vid=s2e1">الحلقة 1</a>'
            '<a href="video.php?vid=s2e2">الحلقة 2</a></section>'
        )
        episodes = self.scrape(
            "https://laroza-tv.bond/view-serie1.php?ser=abc",
            "309165",
            season=2,
            html=html,
            final_url="https://laroza1.hair/view-serie1.php?ser=abc",
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2])
        self.assertEqual(
            episodes[0]["page_url"],
            "https://laroza1.hair/video.php?vid=s2e1",
        )

    def test_laroza_detects_season_panels_without_section_tag_or_specific_class(self):
        html = (
            '<div class="season-content" data-season="1">'
            '<a href="video.php?vid=old">الحلقة 55</a></div>'
            '<div class="episodes-list" data-season="2">'
            '<a href="video.php?vid=s2e1">الحلقة 1</a>'
            '<a href="video.php?vid=s2e2">الحلقة 2</a></div>'
        )
        episodes = self.scrape(
            "https://laroza-tv.bond/view-serie1.php?ser=abc",
            "309165",
            season=2,
            html=html,
            final_url="https://laroza1.hair/view-serie1.php?ser=abc",
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2])
        self.assertTrue(all("s2" in ep["page_url"] for ep in episodes))

    def test_laroza_current_season_collects_all_new_top_chef_episodes(self):
        html = (
            '<section class="ls-season-panel" data-season="9">'
            '<a href="video.php?vid=old">الحلقة 14 الموسم 9</a></section>'
            '<section class="ls-season-panel" data-season="10">'
            '<a href="video.php?vid=e1">الحلقة 1 الموسم 10</a>'
            '<a href="video.php?vid=e2">الحلقة 2 الموسم 10</a>'
            '<a href="video.php?vid=e3">الحلقة 3 الموسم 10</a>'
            '<a href="video.php?vid=e4">الحلقة 4 الموسم 10</a>'
            '</section>'
        )
        episodes = self.scrape(
            "https://laroza-tv.bond/view-serie1.php?ser=top-chef",
            "76456",
            season=10,
            html=html,
            final_url="https://laroza1.hair/view-serie1.php?ser=top-chef",
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2, 3, 4])
        self.assertEqual(
            episodes[-1]["page_url"],
            "https://laroza1.hair/video.php?vid=e4",
        )
        self.assertTrue(all("الموسم 10" in ep["title"] for ep in episodes))

    def test_bet_baba_laroza_season_two_collects_episode_21_only(self):
        html = (
            '<section class="ls-season-panel" data-season="1">'
            '<a href="video.php?vid=s1e32">الحلقة 32</a></section>'
            '<section class="ls-season-panel" data-season="2">'
            '<a href="video.php?vid=s2e20">الحلقة 20</a>'
            '<a href="video.php?vid=s2e21">الحلقة 21</a></section>'
        )
        episodes = self.scrape(
            "https://laroza-tv.bond/view-serie1.php?ser=bet-baba",
            "309165",
            season=2,
            html=html,
            final_url="https://laroza1.monster/view-serie1.php?ser=bet-baba",
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [20, 21])
        self.assertTrue(all("الموسم 2" in ep["title"] for ep in episodes))
        self.assertTrue(all("s2" in ep["page_url"] for ep in episodes))

    def test_ahla_naseeb_search_parser_follows_pagination_and_extracts_65(self):
        from urllib.parse import urlencode

        search = "https://laroza-tv.monster/search.php?" + urlencode({
            "keywords": "احلى نصيب", "page": 1,
        })
        page_one = (
            '<a href="/search.php?keywords=%D8%A7%D8%AD%D9%84%D9%89+%D9%86%D8%B5%D9%8A%D8%A8&page=2">التالي</a>'
            + "".join(
                f'<div class="result"><a href="/video.php?vid=ep{n:03d}">مسلسل أحلى نصيب الحلقة {n}</a></div>'
                for n in range(1, 34)
            )
        )
        page_two = "".join(
            f'<div class="result"><a href="/video.php?vid=ep{n:03d}">مسلسل أحلى نصيب الحلقة {n}</a></div>'
            for n in range(34, 66)
        )
        responses = [
            FakeResponse(page_one, search),
            FakeResponse(page_two, search.replace("page=1", "page=2")),
        ]
        with patch.object(sync_episodes.requests, "get", side_effect=responses) as mocked:
            episodes = sync_episodes.scrape_episodes(
                search, "مسلسل أحلى نصيب", 1, "134:00", series_id="336153"
            )
        self.assertEqual([ep["episode_number"] for ep in episodes], list(range(1, 66)))
        self.assertEqual(episodes[0]["page_url"], "https://laroza-tv.monster/video.php?vid=ep001")
        self.assertEqual(episodes[-1]["page_url"], "https://laroza-tv.monster/video.php?vid=ep065")
        self.assertEqual(mocked.call_count, 2)

    def test_ahla_naseeb_search_parser_rejects_unapproved_source(self):
        with self.assertRaises(sync_episodes.EpisodeListingUnavailableError):
            sync_episodes.scrape_episodes(
                "https://laroza-tv.monster/video.php?vid=61e04fbe5",
                "مسلسل أحلى نصيب", 1, "134:00", series_id="336153"
            )

    def test_ahla_naseeb_laroza_real_card_markup_maps_season_one_episodes_63_to_65(self):
        html = (
            '<section class="ls-episodes">'
            '<article class="ls-card" data-episode="62">'
            '<a href="video.php?vid=before62">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '<span class="ls-episode-number-label">الحلقة <bdi>62</bdi></span>'
            '</a></article>'
            '<article class="ls-card" data-episode="63">'
            '<a href="video.php?vid=9dad2e9bc">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '<span class="ls-episode-number-label">الحلقة <bdi>63</bdi></span>'
            '</a></article>'
            '<article class="ls-card" data-episode="64">'
            '<a href="video.php?vid=9012f893c">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '<span class="ls-episode-number-label">الحلقة <bdi>64</bdi></span>'
            '</a></article>'
            '<article class="ls-card" data-episode="65">'
            '<a href="video.php?vid=61e04fbe5">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '<span class="ls-episode-number-label">الحلقة <bdi>65</bdi></span>'
            '</a></article>'
            '</section>'
        )
        episodes = self.scrape(
            "https://laroza-tv.bond/view-serie1.php?ser=zqdao36nb",
            "336153",
            season=1,
            html=html,
            final_url="https://laroza0.lat/view-serie1.php?ser=zqdao36nb",
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [62, 63, 64, 65])
        self.assertEqual(
            [ep["page_url"] for ep in episodes if ep["episode_number"] >= 63],
            [
                "https://laroza0.lat/video.php?vid=9dad2e9bc",
                "https://laroza0.lat/video.php?vid=9012f893c",
                "https://laroza0.lat/video.php?vid=61e04fbe5",
            ],
        )

    def test_ahla_naseeb_laroza_cards_are_parsed_inside_matching_data_season_panel(self):
        html = (
            '<div class="season-panel" data-season="1">'
            '<article class="ls-card" data-episode="63">'
            '<a href="video.php?vid=9dad2e9bc">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '</a></article>'
            '<article class="ls-card" data-episode="64">'
            '<a href="video.php?vid=9012f893c">'
            '<span class="ls-episode-season-label">الموسم <bdi>1</bdi></span>'
            '</a></article>'
            '</div>'
            '<div class="season-panel" data-season="2">'
            '<article class="ls-card" data-episode="1">'
            '<a href="video.php?vid=s2e1">'
            '<span class="ls-episode-season-label">الموسم <bdi>2</bdi></span>'
            '</a></article></div>'
        )
        episodes = self.scrape(
            "https://laroza0.lat/view-serie1.php?ser=nkkr4rlsx",
            "336153",
            season=1,
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [63, 64])
        self.assertEqual(
            [ep["page_url"] for ep in episodes],
            [
                "https://laroza0.lat/video.php?vid=9dad2e9bc",
                "https://laroza0.lat/video.php?vid=9012f893c",
            ],
        )

    def test_ahla_naseeb_empty_or_challenge_page_is_not_treated_as_stable(self):
        url = "https://laroza-tv.bond/view-serie1.php?ser=zqdao36nb"
        response = FakeResponse(
            "<html><head><title>Just a moment...</title></head>"
            "<body>Checking your browser before accessing</body></html>",
            "https://laroza0.lat/view-serie1.php?ser=nkkr4rlsx",
        )
        with patch.object(sync_episodes.requests, "get", return_value=response):
            with self.assertRaises(sync_episodes.EpisodeListingUnavailableError):
                sync_episodes.scrape_episodes(
                    url, "مسلسل أحلى نصيب", 1, "42:00", series_id="336153"
                )

    def test_ahla_naseeb_uses_data_episode_when_video_link_has_no_episode_text(self):
        html = (
            '<article class="ls-card" data-episode="63">'
            '<a href="video.php?vid=9dad2e9bc">'
            '<span class="ls-episode-season-label">الموسم 1</span>'
            '</a></article>'
            '<article class="ls-card" data-episode="64">'
            '<a href="video.php?vid=9012f893c">'
            '<span class="ls-episode-season-label">الموسم 1</span>'
            '</a></article>'
            '<article class="ls-card" data-episode="1">'
            '<a href="video.php?vid=s2e1">'
            '<span class="ls-episode-season-label">الموسم 2</span>'
            '</a></article>'
        )
        episodes = self.scrape(
            "https://laroza0.lat/view-serie1.php?ser=nkkr4rlsx",
            "336153",
            season=1,
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [63, 64])
        self.assertEqual(
            [ep["page_url"] for ep in episodes],
            [
                "https://laroza0.lat/video.php?vid=9dad2e9bc",
                "https://laroza0.lat/video.php?vid=9012f893c",
            ],
        )

    def test_ahla_naseeb_laroza_flat_cards_exclude_other_seasons_and_non_episode_links(self):
        html = (
            '<article class="ls-card" data-episode="65">'
            '<a href="video.php?vid=s1e65"><span class="ls-episode-season-label">الموسم 1</span>'
            '<span>الحلقة 65</span></a></article>'
            '<article class="ls-card" data-episode="1">'
            '<a href="video.php?vid=s2e1"><span class="ls-episode-season-label">الموسم 2</span>'
            '<span>الحلقة 1</span></a></article>'
            '<article class="ls-card" data-episode="66">'
            '<a href="video.php?vid=promo"><span class="ls-episode-season-label">الموسم 1</span>'
            '<span>إعلان الحلقة 66</span></a></article>'
            '<a href="video.php?vid=outside">الحلقة 67</a>'
        )
        episodes = self.scrape(
            "https://laroza0.lat/view-serie1.php?ser=zqdao36nb",
            "336153",
            season=1,
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [65])

    def test_ahla_naseeb_laroza_episode_index_extracts_all_65_links(self):
        html = "".join(
            f'<a href="/video.php?vid=ep{number:03d}">{number} حلقة</a>'
            for number in range(1, 66)
        )
        episodes = self.scrape(
            "https://laroza-tv.monster/video.php?vid=61e04fbe5",
            "336153",
            season=1,
            html=html,
        )
        self.assertEqual(
            [episode["episode_number"] for episode in episodes],
            list(range(1, 66)),
        )
        self.assertEqual(
            episodes[0]["page_url"],
            "https://laroza-tv.monster/video.php?vid=ep001",
        )
        self.assertEqual(
            episodes[-1]["page_url"],
            "https://laroza-tv.monster/video.php?vid=ep065",
        )

    def test_ahla_naseeb_laroza_episode_index_rejects_incomplete_list(self):
        html = "".join(
            f'<a href="/video.php?vid=ep{number:03d}">{number} حلقة</a>'
            for number in range(1, 65)
        )
        with self.assertRaises(sync_episodes.EpisodeListingUnavailableError):
            self.scrape(
                "https://laroza-tv.monster/video.php?vid=61e04fbe5",
                "336153",
                season=1,
                html=html,
            )

    def test_kirmizi_summer_dry_episode_slug_is_exact(self):
        html = (
            '<a href="/episode/susuz-yaz-4/">الحلقة 4</a>'
            '<a href="/episode/susuz-yaz-5/">الحلقة 5</a>'
            '<a href="/episode/karakuyu-6/">الحلقة 6</a>'
        )
        episodes = self.scrape(
            "https://kirmizi.cam/series/susuz-yaz/",
            "340591",
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [4, 5])

    def test_kirmizi_esref_tek_episode_slug_is_exact(self):
        html = (
            '<a href="/episode/esref-tek-1/">الحلقة 1</a>'
            '<a href="/episode/esref-tek-2/">الحلقة 2</a>'
            '<a href="/episode/susuz-yaz-3/">الحلقة 3</a>'
        )
        episodes = self.scrape(
            "https://kirmizi.cam/series/esref-tek/",
            "337372",
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2])

    def test_missing_episode_ranges_are_discovered_without_replacing_existing(self):
        cases = [
            ({20}, {21}),
            (set(range(1, 63)), {63, 64, 65}),
            ({1}, {2}),
            (set(range(1, 4)), {4, 5}),
            ({1}, {2}),
            (set(range(1, 8)), {8, 9, 10}),
        ]
        for existing, expected_new in cases:
            scraped = [
                {"episode_number": number, "page_url": f"https://example.test/episode-{number}/"}
                for number in sorted(existing | expected_new)
            ]
            existing_urls = {
                f"https://example.test/episode-{number}/" for number in existing
            }
            new_items = sync_episodes.get_new_episodes(
                scraped, set(existing), set(existing_urls)
            )
            self.assertEqual(
                {ep["episode_number"] for ep in new_items},
                expected_new,
            )
            self.assertEqual(
                {ep["episode_number"] for ep in scraped if ep["page_url"] in existing_urls},
                existing,
            )

    def test_mycima_listing_extracts_only_numbered_fransawi_episodes(self):
        html = "".join(
            f'<a href="https://mycinema.top/watch.php?vid=id{n}">الفرنساوي الحلقة {n}</a>'
            for n in range(1, 11)
        ) + (
            '<a href="https://mycinema.top/watch.php?vid=promo">إعلان الحلقة 11</a>'
            '<a href="https://other.example/watch.php?vid=bad">الفرنساوي الحلقة 12</a>'
            '<a href="https://mycinema.top/watch.php?vid=related">مسلسل آخر الحلقة 13</a>'
        )
        episodes = self.scrape(
            "https://mycimashow.online/watch.php?vid=series",
            "311859",
            html=html,
        )
        self.assertEqual(
            [ep["episode_number"] for ep in episodes],
            list(range(1, 11)),
        )
        self.assertEqual(
            episodes[0]["page_url"],
            "https://mycinema.top/watch.php?vid=id1",
        )

    def test_mycima_listing_is_restricted_to_fransawi_series_id(self):
        html = (
            '<a href="https://mycinema.top/watch.php?vid=id1">'
            'الفرنساوي الحلقة 1</a>'
        )
        episodes = self.scrape(
            "https://mycimashow.online/watch.php?vid=series",
            "999999",
            html=html,
        )
        self.assertEqual(episodes, [])

    def test_qask_flat_listing_separates_trainee_seasons(self):
        html = "".join(
            f'<a href="/video-cirak-e{n:02d}/">مسلسل المتدرب الحلقة {n} مترجم</a>'
            for n in range(1, 11)
        ) + "".join(
            f'<a href="/video-cirak-s02-e{n:02d}/">مسلسل المتدرب الموسم الثاني الحلقة {n} مترجم</a>'
            for n in range(1, 11)
        ) + (
            '<a href="/video-other-e11/">مسلسل آخر الحلقة 11</a>'
            '<a href="/video-cirak-s02-e11-trailer/">إعلان الموسم الثاني الحلقة 11</a>'
        )
        url = "https://www.q-ask.video/series/مسلسل-المتدرب/"
        season_one = self.scrape(url, "278272", season=1, html=html)
        season_two = self.scrape(url, "278272", season=2, html=html)
        self.assertEqual(
            [ep["episode_number"] for ep in season_one],
            list(range(1, 11)),
        )
        self.assertEqual(
            [ep["episode_number"] for ep in season_two],
            list(range(1, 11)),
        )
        self.assertTrue(all("/video-cirak-e" in ep["page_url"] for ep in season_one))
        self.assertTrue(all("/video-cirak-s02-e" in ep["page_url"] for ep in season_two))
        self.assertTrue(all("الموسم 1" in ep["title"] for ep in season_one))
        self.assertTrue(all("الموسم 2" in ep["title"] for ep in season_two))

    def test_qask_flat_listing_is_restricted_to_trainee_series_id(self):
        html = '<a href="/video-cirak-e01/">مسلسل المتدرب الحلقة 1</a>'
        episodes = self.scrape(
            "https://www.q-ask.video/series/مسلسل-المتدرب/",
            "999999",
            html=html,
        )
        self.assertEqual(episodes, [])

    def test_akwam_flat_listing_is_limited_to_allowlisted_series(self):
        html = (
            '<a href="/episode/5105/المحامية/الحلقة-1">الحلقة 1</a>'
            '<a href="/episode/5105/المحامية/الحلقة-2">الحلقة 2</a>'
            '<a href="/episode/5105/المحامية/الحلقة-3">إعلان الحلقة 3</a>'
        )
        episodes = self.scrape(
            "https://akwam.ss/series/5105/المحامية",
            "299984",
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2])
        blocked = self.scrape(
            "https://akwam.ss/series/5105/المحامية",
            "888888",
            html=html,
        )
        self.assertEqual(blocked, [])

    def test_kirmizi_flat_series_matches_only_its_episode_slug(self):
        html = (
            '<a href="/episode/karakuyu-1/">الحلقة 1 مسلسل البئر المظلم</a>'
            '<a href="/episode/karakuyu-2/">الحلقة 2 مسلسل البئر المظلم</a>'
            '<a href="/episode/karakuyu-3-trailer/">Trailer الحلقة 3</a>'
            '<a href="/episode/other-3/">الحلقة 3 مسلسل آخر</a>'
            '<a href="/series/other/">مسلسل مقترح آخر</a>'
            '<a href="https://v2.kirmizi.cyou/episode/karakuyu-4/">الحلقة 4</a>'
        )
        episodes = self.scrape(
            "https://kirmizi.cam/series/karakuyu/",
            "340693",
            html=html,
        )
        self.assertEqual([ep["episode_number"] for ep in episodes], [1, 2, 4])
        self.assertEqual(
            [ep["page_url"] for ep in episodes],
            [
                "https://kirmizi.cam/episode/karakuyu-1/",
                "https://kirmizi.cam/episode/karakuyu-2/",
                "https://v2.kirmizi.cyou/episode/karakuyu-4/",
            ],
        )

    def test_kirmizi_sync_does_not_duplicate_existing_or_repeated_episodes(self):
        existing_numbers = {1}
        existing_urls = {"https://kirmizi.cam/episode/karakuyu-1/"}
        scraped = [
            {"episode_number": 1, "page_url": "https://kirmizi.cam/episode/karakuyu-1/"},
            {"episode_number": 2, "page_url": "https://kirmizi.cam/episode/karakuyu-2/"},
            {"episode_number": 2, "page_url": "https://kirmizi.cam/episode/karakuyu-2/"},
        ]
        new_items = sync_episodes.get_new_episodes(
            scraped, existing_numbers, existing_urls
        )
        self.assertEqual([ep["episode_number"] for ep in new_items], [2])
        self.assertEqual(len(existing_numbers), 2)
        self.assertEqual(len(existing_urls), 2)

    def test_extraction_key_filter_keeps_only_requested_new_episodes(self):
        tasks = [
            {"key": "tv_309328_s2_e10"},
            {"key": "tv_322280_s1_e12"},
            {"key": "movie_123"},
        ]
        self.assertEqual(
            filter_tasks_by_keys(tasks, {"tv_309328_s2_e10", "movie_123"}),
            [tasks[0], tasks[2]],
        )


if __name__ == "__main__":
    unittest.main()
