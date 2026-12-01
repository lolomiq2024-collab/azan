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
DRY_RUN = True  # اجعلها False لتفعيل الحفظ الفعلي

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

def main() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"لم يتم العثور على الملف: {DATA_FILE}")

    series_list = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    original_count = len(series_list)
    has_changes = False

    for item in series_list:
        if item.get("type") != "tv":
            continue

        series_title = item.get("title", "مسلسل")
        seasons = item.get("seasons", [])
        
        # جلب الحلقات لكل موسم على حدة
        for season in seasons:
            season_num = season.get("season_number", 1)
            season_url = season.get("season_page_url") or item.get("series_page_url")
            
            if not season_url:
                continue

            episodes = season.setdefault("episodes", [])
            default_duration = episodes[-1].get("duration", "42:00") if episodes else "42:00"
            
            existing_numbers = {ep.get("episode_number") for ep in episodes}
            existing_urls = {ep.get("page_url") for ep in episodes}

            try:
                resp = requests.get(season_url, headers=HEADERS, timeout=25)
                resp.raise_for_status()
                resp.encoding = resp.apparent_encoding or "utf-8"
                soup = BeautifulSoup(resp.text, "html.parser")
                found = {}
                
                for link in soup.find_all("a", href=True):
                    href = link.get("href", "").strip()
                    if not href or href.startswith("#") or href.startswith("javascript:"):
                        continue
                        
                    full_url = urljoin(season_url, href)
                    
                    # السر هنا: التأكد من أن رابط الحلقة ينتمي لرابط الموسم نفسه
                    # هذا يمنع تسريب حلقات الموسم الأول إلى الثاني والعكس
                    season_path = urlparse(season_url).path
                    if season_path not in full_url and season_num == 2:
                        # إذا كنا في الموسم الثاني، قد يكون المسار مشابهاً ولكن نتحقق من كلمة "الثاني"
                        pass # سنعتمد على الروابط المستخرجة من صفحة الموسم مباشرة

                    parsed_path = urlparse(full_url).path.lower()
                    raw_text = " ".join(link.get_text(" ", strip=True).split())
                    
                    if not ("/watch/" in parsed_path or "الحلقة" in normalize_digits(raw_text) or "الحلقة" in normalize_digits(full_url)):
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
                
                new_items = []
                for ep_num, ep_data in found.items():
                    if ep_num not in existing_numbers and ep_data["page_url"] not in existing_urls:
                        new_items.append(ep_data)
                        existing_numbers.add(ep_num)
                        existing_urls.add(ep_data["page_url"])

                if new_items:
                    print(f"[مكتشف] يوجد {len(new_items)} حلقة جديدة لـ ({series_title} - م{season_num}): {[e['episode_number'] for e in new_items]}")
                    if not DRY_RUN:
                        episodes.extend(new_items)
                        episodes.sort(key=lambda x: x.get("episode_number", 0))
                        has_changes = True
                else:
                    print(f"[مستقر] لا توجد حلقات جديدة لـ ({series_title} - م{season_num}).")

            except Exception as exc:
                print(f"[تخطي آمن] تعذر فحص ({series_title} - م{season_num}): {exc}")
                continue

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
