import argparse
import json
import re
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

SUPPORTED_EXTENSIONS = (
    "mp4",
    "m3u8",
    "m3u",
    "mpd",
    "webm",
    "mkv",
    "mov",
    "ts",
    "flv",
)

EXT_PATTERN_PART = "|".join(SUPPORTED_EXTENSIONS)

VIDEO_PATTERN = re.compile(
    rf"""https?://[^\s"'<>\\]+?\.(?:{EXT_PATTERN_PART})(?:\?[^\s"'<>\\]*)?""",
    re.IGNORECASE,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

PLAY_SELECTORS = [
    ".jw-icon-display",
    ".vjs-big-play-button",
    ".plyr__control--overlaid",
    ".fp-play",
    ".play-button",
    ".play-btn",
    ".play",
    "[aria-label*='play' i]",
    "[title*='play' i]",
    "button",
    "video",
    "#player",
    "body",
]


def detect_format(url: str) -> str:
    lower = url.lower()
    for ext in SUPPORTED_EXTENSIONS:
        if re.search(rf"\.{re.escape(ext)}(?:[?#&]|$)", lower):
            return ext
    return "mp4"


def clean(text: str) -> str:
    return text.replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")


def launch_browser(playwright_instance, headless: bool):
    for channel in ("chrome", "msedge", None):
        try:
            if channel:
                return playwright_instance.chromium.launch(channel=channel, headless=headless)
            return playwright_instance.chromium.launch(headless=headless)
        except Exception:
            continue
    raise RuntimeError(
        "لم يتم العثور على متصفح. ثبّت Google Chrome أو Microsoft Edge، "
        "أو شغّل: python -m playwright install chromium"
    )


def try_play(page, rounds: int = 2) -> None:
    """يحاول تشغيل الفيديو في الصفحة وفي كل الإطارات (iframes)."""
    for _ in range(rounds):
        for frame in page.frames:
            try:
                frame.evaluate(
                    "() => document.querySelectorAll('video').forEach(v => "
                    "{ v.muted = true; const p = v.play(); if (p) p.catch(() => {}); })"
                )
            except Exception:
                pass
            for selector in PLAY_SELECTORS:
                try:
                    frame.click(selector, timeout=800, force=True)
                    break
                except Exception:
                    continue
        page.wait_for_timeout(1500)


def collect(page_url, wait_seconds, headless, max_embeds):
    found = {}

    def add(url, referer, source):
        url = clean(url)
        if url not in found:
            found[url] = {
                "url": url,
                "format": detect_format(url),
                "referer": referer,
                "source": source,
            }

    with sync_playwright() as p:
        browser = launch_browser(p, headless=headless)
        context = browser.new_context(user_agent=USER_AGENT)

        current = {"referer": page_url, "source": "page"}

        def handle_response(response):
            req_url = response.url
            if VIDEO_PATTERN.search(req_url):
                add(
                    req_url,
                    response.request.headers.get("referer", current["referer"]),
                    current["source"],
                )

        context.on("response", handle_response)

        page = context.new_page()
        page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(wait_seconds * 1000)
        try_play(page)

        embeds = []
        for frame in page.frames:
            try:
                html = clean(frame.content())
            except Exception:
                continue
            for m in VIDEO_PATTERN.findall(html):
                add(m, frame.url or page_url, "page" if frame == page.main_frame else "iframe")
            if frame != page.main_frame and frame.url.startswith("http"):
                embeds.append(frame.url)

        try:
            for src in page.eval_on_selector_all(
                "iframe[src]", "els => els.map(e => e.getAttribute('src'))"
            ):
                full = urljoin(page_url, src)
                if full.startswith("http"):
                    embeds.append(full)
        except Exception:
            pass

        embeds = list(dict.fromkeys(embeds))[:max_embeds]

        embed_report = []
        for embed_url in embeds:
            before = len(found)
            current["referer"] = embed_url
            current["source"] = embed_url
            sub = context.new_page()
            try:
                sub.set_extra_http_headers({"Referer": page_url})
                sub.goto(embed_url, wait_until="domcontentloaded", timeout=25000)
                sub.wait_for_timeout(min(wait_seconds, 5) * 1000)
                try_play(sub)
                for frame in sub.frames:
                    try:
                        html = clean(frame.content())
                    except Exception:
                        continue
                    for m in VIDEO_PATTERN.findall(html):
                        add(m, embed_url, embed_url)
                status = "ok"
            except Exception as exc:
                status = f"error: {exc}".splitlines()[0]
            finally:
                try:
                    sub.close()
                except Exception:
                    pass
            embed_report.append(
                {"embed": embed_url, "new_links": len(found) - before, "status": status}
            )

        browser.close()

    return list(found.values()), embed_report


def extract_live_links(
    page_url: str, wait_seconds: int = 8, headless: bool = True, max_embeds: int = 10
) -> dict:
    try:
        videos, embed_report = collect(page_url, wait_seconds, headless, max_embeds)
        result = {
            "source_url": page_url,
            "total_found": len(videos),
            "videos": videos,
        }
        if embed_report:
            result["embeds_checked"] = embed_report
        if not videos:
            result["note"] = (
                "لم يتم العثور على روابط. جرّب زيادة --wait أو شغّل مع --show "
                "لمشاهدة المتصفح والضغط على زر التشغيل يدوياً."
            )
        return result
    except Exception as exc:
        return {"source_url": page_url, "error": str(exc)}


def extract_series_episodes(
    series_url: str,
    wait_seconds: int = 8,
    headless: bool = True,
    extract_videos: bool = False,
    max_embeds: int = 10,
) -> dict:
    """يستخرج روابط صفحات المشاهدة (/watch/) لكل حلقة من صفحة المسلسل."""
    watch_urls = []
    seen = set()

    with sync_playwright() as p:
        browser = launch_browser(p, headless=headless)
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.goto(series_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(wait_seconds * 1000)

        hrefs = page.eval_on_selector_all(
            "a[href]", "els => els.map(e => e.getAttribute('href'))"
        )
        for href in hrefs:
            if not href:
                continue
            full_url = clean(urljoin(series_url, href)).split("#")[0]
            parsed = urlparse(full_url)
            if "/watch/" in parsed.path and full_url not in seen:
                seen.add(full_url)
                watch_urls.append(full_url)

        browser.close()

    episodes = []
    for idx, watch_url in enumerate(watch_urls, start=1):
        ep_item = {
            "episode": idx,
            "watch_url": watch_url,
        }
        if extract_videos:
            ep_data = extract_live_links(
                watch_url,
                wait_seconds=wait_seconds,
                headless=headless,
                max_embeds=max_embeds,
            )
            ep_item["videos"] = ep_data.get("videos", [])
        episodes.append(ep_item)

    return {
        "series_url": series_url,
        "total_episodes": len(episodes),
        "episodes": episodes,
    }


def format_output(data: dict) -> str:
    return json.dumps(data, indent=4, ensure_ascii=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=f"استخراج روابط الحلقات (watch) وروابط الفيديو ({' / '.join(SUPPORTED_EXTENSIONS)})"
    )
    parser.add_argument("url", nargs="?", help="رابط صفحة المسلسل أو الحلقة")
    parser.add_argument("--wait", type=int, default=8, help="ثواني الانتظار بعد فتح الصفحة")
    parser.add_argument("--max-embeds", type=int, default=10, help="أقصى عدد من المشغّلات المضمَّنة")
    parser.add_argument("--show", action="store_true", help="إظهار نافذة المتصفح")
    parser.add_argument(
        "--extract-videos",
        action="store_true",
        help="استخراج روابط الفيديو المباشرة لكل حلقة أيضاً عند إدخال رابط مسلسل",
    )
    args = parser.parse_args()

    target_url = (args.url or input("أدخل رابط الصفحة: ")).strip()
    parsed_target = urlparse(target_url)

    if "/series/" in parsed_target.path:
        data = extract_series_episodes(
            target_url,
            wait_seconds=args.wait,
            headless=not args.show,
            extract_videos=args.extract_videos,
            max_embeds=args.max_embeds,
        )
    else:
        data = extract_live_links(
            target_url,
            wait_seconds=args.wait,
            headless=not args.show,
            max_embeds=args.max_embeds,
        )

    output_json = format_output(data)

    print("\nالنتيجة بصيغة JSON:")
    print(output_json)

    output_file = "extracted_videos.json"
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(output_json)

    print(f"\nتم حفظ النتيجة في الملف: {output_file}")

    if "episodes" in data:
        print("\nروابط المشاهدة المستخرجة لكل حلقة:")
        for ep in data["episodes"]:
            print(f"- الحلقة {ep['episode']}: {ep['watch_url']}")

    streams = [v for v in data.get("videos", []) if v["format"] in SUPPORTED_EXTENSIONS]
    if streams:
        best = next((v for v in streams if "master" in v["url"].lower()), streams[0])
        out_ext = best["format"] if best["format"] not in ("m3u8", "m3u") else "mp4"
        print("\nأمر التحميل (انسخه كما هو):\n")
        print(
            f'ffmpeg -headers "Referer: {best["referer"]}" -i "{best["url"]}" -c copy video.{out_ext}'
        )
