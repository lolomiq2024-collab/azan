from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
import requests

DATA_FILE = Path("channels/series_list.json")
BACKUP_FILE = Path("channels/series_list.backup.json")

# اجعلها True في أول تشغيل لمعاينة الحلقات في السجل دون تعديل الملف
# ثم اجعلها False لتفعيل الكتابة الفعلية في channels/series_list.json
DRY_RUN = False

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

def normalize_digits(text: str) -> str:
    return text.translate(ARABIC_DIGITS)

def validate_schema(data: list[dict], original_count: int) -> None:
    if not isinstance(data, list) or len(data) < original_count:
        raise ValueError("فشل الفحص: قائمة المسلسلات ناقصة أو غير صالحة.")
    for item in data:
        if not isinstance(item, dict) or "title" not in item:
            raise ValueError("فشل الفحص: عنصر مسلسل تالف.")
        if item.get("type") == "tv":
            for season in item.get("seasons", []):
                for ep in season.get("episodes", []):
                    if not isinstance(ep.get("episode_number"), int):
                        raise ValueError(f"رقم حلقة غير صالح في {item.get('title')}")
                    url = ep.get("page_url", "")
                    if not isinstance(url, str) or not url.startswith("http"):
                        raise ValueError(f"رابط حلقة غير صالح في {item.get('title')}")

def safe_save(path: Path, data: list[dict], original_count: int) -> None:
    validate_schema(data, original_count)
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    json.loads(serialized)
    if path.exists():
        shutil.copy2(path, BACKUP_FILE)
    temp_file = path.with_suffix(".tmp")
    temp_file.write_text(serialized, encoding="utf-8")
    temp_file.replace(path)

def extract_episode_number(text: str, url: str) -> int | None:
    combined = f"{normalize_digits(text)} {normalize_digits(url)}"
    patterns = [
        r"الحلقة\s*[-_:/]?\s*(\d+)",
        r"الحلقه\s*[-_:/]?\s*(\d+)",
        r"(?:episode|ep)\s*[-_:/]?\s*(\d+)",
        r"(?:%d8%a7%d9%84%d8%ad%d9%84%d9%82%d8%a9|الحلقة)[-_](\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, combined, flags=re.IGNORECASE)
        if match:
            num = int(match.group(1))
            if num > 0:
                return num
    return None

def resolve_watch_page(episode_url: str) -> tuple[str, str | None] | None:
    """صفحة /episode/ لا تحوي مشغّلاً: نأخذ منها رابط زر «مشاهدة» (/watch/) ومدة الحلقة."""
    id_match = re.search(r"/episode/(\d+)", urlparse(episode_url).path)
    if not id_match:
        return None
    resp = requests.get(episode_url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")
    for link in soup.select("a.link-show[href]"):
        watch_url = urljoin(episode_url, link["href"].strip())
        # رقم الحلقة في رابط المشاهدة يجب أن يطابق رقمها في رابط صفحتها
        watch_match = re.match(r"/watch/\d+/(\d+)(?:/|$)", urlparse(watch_url).path)
        if watch_match and watch_match.group(1) == id_match.group(1):
            text = normalize_digits(soup.get_text(" "))
            minutes = re.search(r"مدة\s+(?:المسلسل|الحلقة)\s*:\s*(\d+)\s*دقيقة", text)
            duration = f"{int(minutes.group(1))}:00" if minutes and int(minutes.group(1)) else None
            return watch_url, duration
    return None

def use_watch_url(ep: dict, series_title: str) -> bool:
    """يستبدل رابط /episode/ برابط المشاهدة. يعيد False إن تعذر ذلك."""
    if "/episode/" not in ep.get("page_url", ""):
        return True
    try:
        resolved = resolve_watch_page(ep["page_url"])
    except Exception as exc:
        print(f"[تخطي آمن] تعذر فتح صفحة الحلقة {ep.get('episode_number')} من ({series_title}): {exc}")
        return False
    if resolved is None:
        print(f"[تخطي آمن] لا يوجد رابط مشاهدة للحلقة {ep.get('episode_number')} من ({series_title}).")
        return False
    ep["page_url"], duration = resolved
    if duration:
        ep["duration"] = duration
    return True

def scrape_episodes(series_url, series_title, season_num, default_duration):
    resp = requests.get(series_url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")
    found: dict[int, dict] = {}
    for link in soup.find_all("a", href=True):
        href = link.get("href", "").strip()
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue
        full_url = urljoin(series_url, href)
        parsed_path = urlparse(full_url).path.lower()
        raw_text = " ".join(link.get_text(" ", strip=True).split())
        if not (
            "/watch/" in parsed_path
            or "episode" in parsed_path
            or "الحلقة" in normalize_digits(raw_text)
            or "الحلقة" in normalize_digits(full_url)
        ):
            continue
        ep_num = extract_episode_number(raw_text, full_url)
        if ep_num is None or ep_num in found:
            continue
        found[ep_num] = {
            "episode_number": ep_num,
            "title": f"{series_title} - الموسم {season_num} - الحلقة {ep_num}",
            "duration": default_duration,
            "page_url": full_url,
        }
    return [found[num] for num in sorted(found.keys())]

def main() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"لم يتم العثور على الملف: {DATA_FILE}")
    series_list = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    original_count = len(series_list)
    has_changes = False
    for item in series_list:
        if item.get("type") != "tv":
            continue
        series_url = item.get("series_page_url")
        series_title = item.get("title", "مسلسل")
        seasons = item.get("seasons", [])
        # إصلاح الحلقات المحفوظة سابقاً بروابط /episode/
        for season in seasons:
            for ep in season.get("episodes", []):
                if "/episode/" in ep.get("page_url", "") and use_watch_url(ep, series_title):
                    print(f"[إصلاح] رابط مشاهدة للحلقة {ep.get('episode_number')} من ({series_title}).")
                    has_changes = True
        if not series_url or not seasons:
            continue
        target_season = seasons[-1]
        season_num = target_season.get("season_number", 1)
        episodes = target_season.setdefault("episodes", [])
        default_duration = episodes[-1].get("duration", "42:00") if episodes else "42:00"
        existing_numbers = {ep.get("episode_number") for ep in episodes}
        existing_urls = {ep.get("page_url") for ep in episodes}
        try:
            scraped = scrape_episodes(series_url, series_title, season_num, default_duration)
        except Exception as exc:
            print(f"[تخطي آمن] تعذر فحص ({series_title}): {exc}")
            continue
        new_items = []
        for ep in scraped:
            if (ep["episode_number"] not in existing_numbers
                    and ep["page_url"] not in existing_urls):
                # لا نضيف حلقة بلا رابط مشاهدة؛ ستُعاد محاولتها في التشغيل التالي
                if not use_watch_url(ep, series_title):
                    continue
                new_items.append(ep)
                existing_numbers.add(ep["episode_number"])
                existing_urls.add(ep["page_url"])
        if new_items:
            print(f"[مكتشف] يوجد {len(new_items)} حلقة جديدة لـ ({series_title}): "
                  f"{[e['episode_number'] for e in new_items]}")
            if not DRY_RUN:
                episodes.extend(new_items)
                episodes.sort(key=lambda x: x.get("episode_number", 0))
                has_changes = True
        else:
            print(f"[مستقر] لا توجد حلقات جديدة لـ ({series_title}).")
    if DRY_RUN:
        print("[وضع المعاينة DRY_RUN=True] لم يتم تعديل channels/series_list.json.")
        return
    if has_changes:
        safe_save(DATA_FILE, series_list, original_count)
        print("[نجاح] تم تحديث channels/series_list.json بأمان.")
    else:
        print("[لا تغيير] لم تتم إضافة حلقات جديدة.")

if __name__ == "__main__":
    main()