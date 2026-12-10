from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import html as html_lib
from urllib.parse import unquote, urljoin, urlparse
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

# صيغ الفيديو المدعومة: ملفات مباشرة (تُفضَّل) ثم قوائم البث (m3u8/mpd)
DIRECT_EXTS = ("mp4", "mkv", "webm", "mov", "m4v", "avi", "flv", "wmv", "3gp")
STREAM_EXTS = ("m3u8", "mpd", "ism")
ALL_EXTS = DIRECT_EXTS + STREAM_EXTS
VIDEO_URL_RE = re.compile(
    r"https?://[^\s\"'<>\\()\[\]{}]+?\.(?:%s)(?![A-Za-z0-9])(?:\?[^\s\"'<>\\()\[\]{}]*)?"
    % "|".join(ALL_EXTS),
    flags=re.IGNORECASE,
)
MAX_IFRAMES = 3
MIN_VIDEO_URL_LEN = 20

def video_rank(url: str) -> int:
    """رقم أصغر = أفضل. mkv/mp4 أولاً ثم بقية الملفات المباشرة ثم m3u8/mpd."""
    path = urlparse(url).path.lower()
    if path.endswith(".mkv"):
        return 0
    if path.endswith(".mp4"):
        return 1
    if path.endswith(DIRECT_EXTS_DOT):
        return 2
    if path.endswith(".m3u8"):
        return 3
    return 4

DIRECT_EXTS_DOT = tuple("." + e for e in DIRECT_EXTS)

def find_video_urls(html_text: str, base_url: str) -> list[str]:
    """استخراج روابط الفيديو من نص HTML (الوسوم + النصوص داخل السكربتات)."""
    found: list[str] = []
    cleaned = html_lib.unescape(html_text).replace("\\/", "/").replace("\\u0026", "&")
    found.extend(VIDEO_URL_RE.findall(cleaned))
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup.find_all(["video", "source", "a", "link", "meta"]):
        for attr in ("src", "data-src", "href", "content"):
            val = (tag.get(attr) or "").strip()
            if not val:
                continue
            absolute = urljoin(base_url, val)
            path = urlparse(absolute).path.lower()
            if path.endswith(tuple("." + e for e in ALL_EXTS)):
                found.append(absolute)
    return found

def resolve_video_url(watch_url: str) -> str | None:
    """يفتح صفحة الحلقة (وحتى 3 iframes) ويعيد أفضل رابط فيديو، أو None."""
    candidates: list[str] = []
    try:
        resp = requests.get(watch_url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
    except Exception as exc:
        print(f"     [خطأ] تعذر فتح صفحة الحلقة {watch_url}: {exc}")
        return None
    candidates.extend(find_video_urls(resp.text, watch_url))

    if not candidates:
        soup = BeautifulSoup(resp.text, "html.parser")
        iframes = []
        for fr in soup.find_all("iframe"):
            src = (fr.get("src") or fr.get("data-src") or "").strip()
            if src and not src.startswith(("about:", "javascript:")):
                iframes.append(urljoin(watch_url, src))
        for frame_url in iframes[:MAX_IFRAMES]:
            try:
                headers = dict(HEADERS, Referer=watch_url)
                r = requests.get(frame_url, headers=headers, timeout=25)
                r.raise_for_status()
                r.encoding = r.apparent_encoding or "utf-8"
                candidates.extend(find_video_urls(r.text, frame_url))
            except Exception as exc:
                print(f"     [تحذير] تعذر فتح iframe {frame_url}: {exc}")
            if candidates:
                break

    candidates = [u for u in dict.fromkeys(candidates) if len(u) >= MIN_VIDEO_URL_LEN]
    if not candidates:
        return None
    return sorted(candidates, key=video_rank)[0]

def fetch_soup(url: str) -> BeautifulSoup:
    resp = requests.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return BeautifulSoup(resp.text, "html.parser")

def scrape_episodes(soup, series_url, series_title, season_num, default_duration):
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

# ---------- اكتشاف المواسم الجديدة تلقائياً ----------
ARABIC_ORDINALS = {
    "الاول": 1, "الأول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4, "الخامس": 5,
    "السادس": 6, "السابع": 7, "الثامن": 8, "التاسع": 9, "العاشر": 10,
}

def _clean(text: str) -> str:
    text = normalize_digits(unquote(text)).replace("-", " ").replace("_", " ")
    text = re.sub(r"[أإآ]", "ا", text)
    return " ".join(text.split())

def season_number_from(text: str) -> int | None:
    text = _clean(text)
    m = re.search(r"(?:الموسم|موسم|season)\s*(\d+)", text, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:الموسم|موسم)\s*(\S+)", text)
    if m:
        word = m.group(1)
        for ordinal, num in ARABIC_ORDINALS.items():
            if word == _clean(ordinal):
                return num
    return None

def find_newer_seasons(soup, series_url, series_title, current_season) -> list[tuple[int, str]]:
    """يبحث في صفحة المسلسل عن روابط مواسم أحدث لنفس المسلسل (مثل: بيت بابا الموسم الثاني)."""
    base_title = _clean(series_title.replace("مسلسل", ""))
    current_path = urlparse(series_url).path.rstrip("/")
    found: dict[int, str] = {}
    for link in soup.find_all("a", href=True):
        full_url = urljoin(series_url, link["href"].strip()).split("#")[0]
        path = urlparse(full_url).path
        if "/series/" not in path.lower() or path.rstrip("/") == current_path:
            continue
        label = f"{link.get_text(' ', strip=True)} {link.get('title', '')} {path}"
        if base_title and base_title not in _clean(label):
            continue
        num = season_number_from(label)
        if num and num > current_season and num not in found:
            found[num] = full_url
    return sorted(found.items())

def sync_season(soup, page_url, series_title, season) -> list[dict]:
    """يضيف الحلقات الجديدة إلى الموسم ويعيد قائمة المضاف."""
    season_num = season.get("season_number", 1)
    episodes = season.setdefault("episodes", [])
    default_duration = episodes[-1].get("duration", "42:00") if episodes else "42:00"
    existing_numbers = {ep.get("episode_number") for ep in episodes}
    existing_urls = {ep.get("page_url") for ep in episodes}
    new_items = []
    for ep in scrape_episodes(soup, page_url, series_title, season_num, default_duration):
        if (ep["episode_number"] not in existing_numbers
                and ep["page_url"] not in existing_urls):
            new_items.append(ep)
            existing_numbers.add(ep["episode_number"])
            existing_urls.add(ep["page_url"])
    # لكل حلقة جديدة: استخراج رابط الفيديو المباشر (mkv/mp4/m3u8...) وإلا يبقى رابط الصفحة
    for ep in new_items:
        watch_url = ep["page_url"]
        video_url = resolve_video_url(watch_url)
        if video_url:
            ep["page_url"] = video_url
            print(f"     [فيديو] الحلقة {ep['episode_number']}: {video_url}")
        else:
            print(f"     [بدون رابط فيديو] الحلقة {ep['episode_number']}: "
                  f"سيُحفظ رابط الصفحة {watch_url}")
    if new_items:
        print(f"[مكتشف] يوجد {len(new_items)} حلقة جديدة لـ ({series_title}) "
              f"الموسم {season_num}: {[e['episode_number'] for e in new_items]}")
        if not DRY_RUN:
            episodes.extend(new_items)
            episodes.sort(key=lambda x: x.get("episode_number", 0))
    return new_items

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
        if not series_url or not seasons:
            continue
        added_any = False
        try:
            soup = fetch_soup(series_url)
        except Exception as exc:
            print(f"[تخطي آمن] تعذر فحص ({series_title}): {exc}")
            continue
        if sync_season(soup, series_url, series_title, seasons[-1]):
            added_any = True
        # مواسم أحدث مرتبطة من صفحة الموسم الحالي
        for num, season_url in find_newer_seasons(
                soup, series_url, series_title, seasons[-1].get("season_number", 1)):
            print(f"[موسم جديد] ({series_title}) الموسم {num}: {season_url}")
            try:
                season_soup = fetch_soup(season_url)
            except Exception as exc:
                print(f"[تخطي آمن] تعذر فتح الموسم {num} لـ ({series_title}): {exc}")
                break
            new_season = {"season_number": num, "episodes": []}
            if not sync_season(season_soup, season_url, series_title, new_season):
                print(f"[تخطي] لم تُعثر حلقات في الموسم {num} لـ ({series_title}).")
                break
            if not DRY_RUN:
                seasons.append(new_season)
                # من الآن فصاعداً يُفحص الموسم الأحدث
                item["series_page_url"] = season_url
            added_any = True
        if added_any:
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