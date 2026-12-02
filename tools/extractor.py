import argparse
import json
import re
from urllib.parse import urljoin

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

# عناصر شائعة لزر التشغيل في المشغّلات المختلفة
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


def try_play(page, rounds: int = 2) -> None:
    """يحاول تشغيل الفيديو في الصفحة وفي كل الإطارات (iframes)."""
    for _ in range(rounds):
        for frame in page.frames:
            # تشغيل مباشر عبر عنصر video إن وُجد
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
        browser = None
        # الأفضل استخدام Chrome أو Edge المثبَّت، وإلا المتصفح المرفق مع Playwright
        for channel in ("chrome", "msedge", None):
            try:
                if channel:
                    browser = p.chromium.launch(channel=channel, headless=headless)
                else:
                    browser = p.chromium.launch(headless=headless)
                break
            except Exception:
                continue
        if browser is None:
            raise RuntimeError(
                "لم يتم العثور على متصفح. ثبّت Google Chrome أو Microsoft Edge، "
                "أو شغّل: python -m playwright install chromium"
            )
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

        # الروابط الموجودة في HTML الصفحة وإطاراتها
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

        # روابط iframe المكتوبة في الـ HTML ولم تُحمَّل بعد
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

        # فتح كل مشغّل مضمَّن مباشرة مع referer الصفحة الأصلية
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


def format_output(data: dict) -> str:
    return json.dumps(data, indent=4, ensure_ascii=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=f"استخراج روابط الفيديو الحية ({' / '.join(SUPPORTED_EXTENSIONS)})"
    )
    parser.add_argument("url", nargs="?", help="رابط الصفحة")
    parser.add_argument("--wait", type=int, default=8, help="ثواني الانتظار بعد فتح الصفحة")
    parser.add_argument("--max-embeds", type=int, default=10, help="أقصى عدد من المشغّلات المضمَّنة")
    parser.add_argument("--show", action="store_true", help="إظهار نافذة المتصفح")
    args = parser.parse_args()

    target_url = (args.url or input("أدخل رابط الصفحة: ")).strip()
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

    # أمر ffmpeg جاهز للنسخ (يفضَّل رابط master)
    streams = [v for v in data.get("videos", []) if v["format"] in SUPPORTED_EXTENSIONS]
    if streams:
        best = next((v for v in streams if "master" in v["url"].lower()), streams[0])
        out_ext = best["format"] if best["format"] not in ("m3u8", "m3u") else "mp4"
        print("\nأمر التحميل (انسخه كما هو):\n")
        print(
            f'ffmpeg -headers "Referer: {best["referer"]}" -i "{best["url"]}" -c copy video.{out_ext}'
        )
