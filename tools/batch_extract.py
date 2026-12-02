"""استخراج الروابط المباشرة لقائمة كاملة من channels/extract_list.json.

يجمع بين طريقتين:
  1) yt-dlp: سريع، يُجرَّب أولاً.
  2) Playwright (tools/extractor.py): احتياطي عند فشل yt-dlp، يلتقط روابط الفيديو من المتصفح.

التشغيل من جذر المستودع:
    PYTHONPATH=. python tools/batch_extract.py
    PYTHONPATH=. python tools/batch_extract.py --input channels/extract_list.json --output channels/links.json
"""

import argparse
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from tools.extractor import SUPPORTED_EXTENSIONS, USER_AGENT, detect_format, extract_live_links

DEFAULT_INPUT = "channels/extract_list.json"
DEFAULT_OUTPUT = "channels/links.json"

DIRECT_FILE_PATTERN = re.compile(
    rf"\.(?:{'|'.join(SUPPORTED_EXTENSIONS)})(?:[?#]|$)", re.IGNORECASE
)


def is_direct_file(url: str) -> bool:
    """هل الرابط نفسه ملف فيديو مباشر (لا يحتاج استخراج)؟"""
    return bool(DIRECT_FILE_PATTERN.search(urlparse(url).path))


def extract_with_ytdlp(page_url: str):
    """يعيد (direct_url, referer) أو (None, None)."""
    try:
        import yt_dlp
    except ImportError:
        return None, None

    parsed = urlparse(page_url)
    origin = f"{parsed.scheme}://{parsed.netloc}/"
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "format": "best[ext=mp4]/best[ext=mkv]/best",
        "http_headers": {"User-Agent": USER_AGENT, "Referer": origin},
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(page_url, download=False)
    except Exception as exc:
        print(f"    yt-dlp فشل: {str(exc).splitlines()[0][:120]}")
        return None, None

    if not info:
        return None, None
    if info.get("entries"):
        info = next((e for e in info["entries"] if e), info)
    if info.get("url"):
        return info["url"], origin
    formats = [f for f in info.get("formats") or [] if f.get("url")]
    if formats:
        # أفضل جودة حسب الارتفاع ثم معدل البت، وليس بالضرورة آخر عنصر
        best = max(formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], origin
    return None, None


def extract_with_browser(page_url: str, wait_seconds: int):
    """يعيد (direct_url, referer) أو (None, None) باستخدام Playwright."""
    data = extract_live_links(page_url, wait_seconds=wait_seconds, headless=True)
    videos = data.get("videos", [])
    if not videos:
        if data.get("error"):
            print(f"    المتصفح فشل: {data['error'][:120]}")
        return None, None
    best = next((v for v in videos if "master" in v["url"].lower()), videos[0])
    return best["url"], best.get("referer")


def process_item(item: dict, wait_seconds: int, use_browser: bool) -> dict:
    page_url = item.get("url", "")
    direct_url, referer, method = None, None, None

    if is_direct_file(page_url):
        direct_url, method = page_url, "direct"
    else:
        direct_url, referer = extract_with_ytdlp(page_url)
        if direct_url:
            method = "yt-dlp"
        elif use_browser:
            direct_url, referer = extract_with_browser(page_url, wait_seconds)
            if direct_url:
                method = "browser"

    return {
        "tmdb": item.get("tmdb"),
        "title": item.get("title", "Unknown"),
        "type": item.get("type"),
        "format": detect_format(direct_url) if direct_url else None,
        "method": method,
        "page_url": page_url,
        "direct_url": direct_url,
        "referer": referer,
    }


def main():
    parser = argparse.ArgumentParser(description="استخراج الروابط المباشرة لقائمة عناصر")
    parser.add_argument("--input", default=DEFAULT_INPUT)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--wait", type=int, default=8, help="ثواني الانتظار في وضع المتصفح")
    parser.add_argument("--delay", type=float, default=2, help="تأخير بين العناصر لتجنب الحظر")
    parser.add_argument("--no-browser", action="store_true", help="تعطيل الاحتياطي عبر Playwright")
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"الملف {input_path} غير موجود!")
        return 1

    items = json.loads(input_path.read_text(encoding="utf-8"))
    print(f"تم العثور على {len(items)} عنصر. جاري المعالجة...")

    results = []
    for index, item in enumerate(items, start=1):
        if not item.get("url"):
            continue
        print(f"[{index}/{len(items)}] {item.get('title', 'Unknown')}")
        result = process_item(item, args.wait, use_browser=not args.no_browser)
        if result["direct_url"]:
            print(f"  -> تم ({result['method']}، صيغة: {result['format']})")
        else:
            print("  -> فشل")
        results.append(result)
        time.sleep(args.delay)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    ok = sum(1 for r in results if r["direct_url"])
    print(f"\nتم حفظ النتائج في {output_path} ({ok}/{len(results)} ناجح)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
