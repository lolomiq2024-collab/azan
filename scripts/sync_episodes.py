from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

DATA_FILE = Path("channels/series_list.json")
BACKUP_FILE = Path("channels/series_list.backup.json")
DRY_RUN = False  # اجعلها False بعد التأكد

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

def get_best_video_url(found_urls: list[str]) -> str | None:
    """اختيار أفضل رابط: يفضل mp4/mkv على m3u8"""
    if not found_urls:
        return None
    # إزالة التكرار
    unique_urls = list(set(found_urls))
    # البحث عن mp4 أو mkv أولاً
    for url in unique_urls:
        if ".mp4" in url.lower() or ".mkv" in url.lower():
            return url
    # إذا لم يوجد، نعود لأول رابط m3u8
    return unique_urls[0]

def main() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"لم يتم العثور على الملف: {DATA_FILE}")

    series_list = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    original_count = len(series_list)
    has_changes = False

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080}
        )
        page = context.new_page()

        for item in series_list:
            if item.get("type") != "tv":
                continue

            series_title = item.get("title", "مسلسل")
            seasons = item.get("seasons", [])
            
            series_url = item.get("series_page_url")
            if not series_url:
                continue

            target_season = seasons[0] if seasons else {"season_number": 1, "episodes": []}
            season_num = target_season.get("season_number", 1)
            episodes = target_season.setdefault("episodes", [])
            
            existing_numbers = {ep.get("episode_number") for ep in episodes}

            try:
                print(f"[جاري الفحص] {series_title} - الموسم {season_num}")
                page.goto(series_url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                
                # 1. جمع روابط صفحات الحلقات أولاً
                html_content = page.content()
                soup = BeautifulSoup(html_content, "html.parser")
                episode_pages = {}
                
                for link in soup.find_all("a", href=True):
                    href = link.get("href", "").strip()
                    if not href or href.startswith("#") or href.startswith("javascript:"):
                        continue
                        
                    full_url = urljoin(series_url, href)
                    parsed_path = urlparse(full_url).path.lower()
                    raw_text = " ".join(link.get_text(" ", strip=True).split())
                    
                    if not ("/watch/" in parsed_path or "الحلقة" in normalize_digits(raw_text)):
                        continue
                        
                    ep_num = extract_episode_number(raw_text, full_url)
                    if ep_num is None or ep_num in episode_pages:
                        continue
                        
                    episode_pages[ep_num] = full_url

                print(f"  -> تم العثور على {len(episode_pages)} صفحة حلقة. جاري استخراج روابط الفيديو...")

                # 2. زيارة كل صفحة حلقة لاصطياد الروابط
                new_items = []
                for ep_num, watch_page_url in episode_pages.items():
                    if ep_num in existing_numbers:
                        continue

                    print(f"     - فحص الحلقة {ep_num}...")
                    
                    found_video_urls = []
                    def capture_response(response):
                        url_lower = response.url.lower()
                        content_type = response.headers.get("content-type", "").lower()
                        
                        # اصطياد أي رابط فيديو
                        if (".m3u8" in url_lower or 
                            ".mp4" in url_lower or 
                            ".mkv" in url_lower or
                            "video/mp4" in content_type or
                            "video/x-matroska" in content_type or
                            "application/vnd.apple.mpegurl" in content_type):
                            found_video_urls.append(response.url)
                            print(f"       [مرشح] {response.url}")

                    page.on("response", capture_response)
                    
                    try:
                        page.goto(watch_page_url, timeout=60000, wait_until="domcontentloaded")
                        try:
                            page.click("video", timeout=3000)
                        except:
                            pass
                        page.wait_for_timeout(5000)
                    except Exception as e:
                        print(f"       [خطأ] فشل فتح الصفحة: {e}")
                    
                    page.remove_listener("response", capture_response)

                    best_url = get_best_video_url(found_video_urls)
                    if best_url:
                        print(f"       [تم الاختيار] {best_url}")
                        new_items.append({
                            "episode_number": ep_num,
                            "title": f"{series_title} - الحلقة {ep_num}",
                            "duration": "45:00",
                            "page_url": best_url,
                        })
                        existing_numbers.add(ep_num)
                    else:
                        print(f"       [تحذير] لم يتم العثور على رابط فيديو صالح للحلقة {ep_num}.")

                if new_items:
                    print(f"[مكتشف] يوجد {len(new_items)} حلقة جديدة بروابط مباشرة لـ ({series_title})")
                    if not DRY_RUN:
                        episodes.extend(new_items)
                        episodes.sort(key=lambda x: x.get("episode_number", 0))
                        has_changes = True
                else:
                    print(f"[مستقر] لا توجد حلقات جديدة أو لم يتم العثور على روابط.")

            except Exception as exc:
                print(f"[تخطي آمن] تعذر فحص ({series_title}): {exc}")
                continue

        browser.close()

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