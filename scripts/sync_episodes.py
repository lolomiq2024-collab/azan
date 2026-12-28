from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import html as html_lib
from urllib.parse import parse_qs, urlencode, unquote, urljoin, urlparse
from bs4 import BeautifulSoup
import requests

DATA_FILE = Path("channels/series_list.json")
BACKUP_FILE = Path("channels/series_list.backup.json")

# اجعلها True في أول تشغيل لمعاينة الحلقات في السجل دون تعديل الملف
# ثم اجعلها False لتفعيل الكتابة الفعلية في channels/series_list.json
DRY_RUN = os.environ.get("EPISODE_SYNC_DRY_RUN", "false").strip().lower() in ("1", "true", "yes", "on")

# عند طلب الإدارة، احصر التشغيل في رقم TMDB واحد فقط؛ لا تمر على بقية المسلسلات.
TARGET_TMDB_ID = os.environ.get("TARGET_TMDB_ID", "").strip()
if TARGET_TMDB_ID and (not TARGET_TMDB_ID.isdigit() or int(TARGET_TMDB_ID) <= 0):
    raise ValueError("TARGET_TMDB_ID must be a positive numeric TMDB id.")

# أسماء slug التي تستعملها صفحات حلقات qeseh.net وتختلف عن slug صفحة المسلسل.
QESSEH_EPISODE_SLUGS = {
    "302063": ("tasak-bu-deniz", "tasacak-bu-deniz"),
    "300388": ("guller-ve-gunahlar", "guller-gunahlar"),
    "309328": ("yeralti",),
}

# صفحة q-ask الخاصة بالمتدرب تعرض روابط موسمية مسطحة ذات نمط slug موثق.
QASK_SERIES_IDS = {"278272": "cirak"}
MYCIMA_SERIES_IDS = {"311859"}

# قائمة سماح صريحة: المسلسلات العربية والتركية والبرامج العربية المتفق عليها فقط.
# تشمل القائمة الأعمال الحالية المعتمدة، وتستبعد الأنمي والكرتون وعمر بن الخطاب وأي عمل غير مدرج.
ALLOWED_SYNC_SERIES_IDS = {
    "302063", "300388", "322280", "309328", "330784", "309165",
    "307825", "336153", "299984", "76456", "340693", "340591",
    "337372", "344149", "278272", "311859", "303324",
}

# صفحات محددة لا تحتوي على أقسام مواسم، لكن صفحتها مخصصة لمسلسل واحد.
FLAT_AKWAM_SERIES = {"299984"}
# صفحات لاروزا المسطحة الموثقة: أحلى نصيب وبيت بابا؛ بقية المسلسلات لا تتأثر.\n# فحص بيت بابا يستخدم المضيف النهائي بعد التحويل، مع حصر القارئ بمعرّف TMDB.
LAROZA_FLAT_SERIES = {"336153", "309165"}
LAROZA_HOST_SUFFIXES = ("laroza0.lat", "laroza-tv.bond", "laroza-tv.monster")
KIRMIZI_HOST_SUFFIXES = ("kirmizi.cam", "kirmizi.cyou")
PROMO_MARKERS = ("إعلان", "اعلان", "fragman", "trailer", "promo")

class CloudflareRateLimitError(RuntimeError):
    """توقف فوري عند حدّ Cloudflare لمنع تكرار الطلبات وتوسيع الحظر."""

class EpisodeListingUnavailableError(RuntimeError):
    """صفحة المصدر لم تعرض بنية الحلقات المتوقعة؛ لا تعتبرها صفحة مستقرة."""


def safe_get(url: str, headers: dict | None = None, timeout: int = 25):
    response = requests.get(url, headers=headers or HEADERS, timeout=timeout)
    if getattr(response, "status_code", None) == 429:
        retry_after = getattr(response, "headers", {}).get("Retry-After", "")
        detail = f" (Retry-After: {retry_after})" if retry_after else ""
        raise CloudflareRateLimitError(
            f"Cloudflare أعاد 429 للموقع {url}{detail}. أُوقف الفحص فوراً دون إعادة الطلب."
        )
    return response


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
    combined = f"{normalize_digits(text)} {normalize_digits(unquote(url))}"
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


def extract_kirmizi_episode_number(url: str, series_slug: str) -> int | None:
    """اقبل فقط رابط حلقة قرمزي المطابق تماماً لمسلسل الصفحة."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not any(host == suffix or host.endswith("." + suffix) for suffix in KIRMIZI_HOST_SUFFIXES):
        return None
    match = re.fullmatch(
        rf"/episode/{re.escape(series_slug)}-(\d+)/?",
        unquote(parsed.path).lower(),
    )
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


def get_new_episodes(scraped: list[dict], existing_numbers: set, existing_urls: set) -> list[dict]:
    """استبعد الحلقات الموجودة مسبقاً، مع منع التكرار داخل دفعة الاستخراج نفسها."""
    new_items = []
    for ep in scraped:
        if ep["episode_number"] not in existing_numbers and ep["page_url"] not in existing_urls:
            new_items.append(ep)
            existing_numbers.add(ep["episode_number"])
            existing_urls.add(ep["page_url"])
    return new_items


def normalize_episode_page_url(url: str) -> str:
    """اجعل رابط حلقة 3shq رابط المشاهدة الفعلي لا صفحة المعلومات."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not (host == "3shq.net" or host.endswith(".3shq.net")):
        return url
    path = parsed.path.rstrip("/")
    if not path or path.lower().endswith("/see"):
        return url
    return url.rstrip("/") + "/see/"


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
DIRECT_EXTS_DOT = tuple("." + e for e in DIRECT_EXTS)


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


def browser_sniff(watch_url: str, wait_ms: int = 12000) -> list[str]:
    """احتياطي: يفتح الصفحة بمتصفح حقيقي (Playwright) ويلتقط روابط الفيديو من طلبات الشبكة."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("     [تحذير] playwright غير مثبّت، تم تخطي الالتقاط بالمتصفح.")
        return []
    found: list[str] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(user_agent=HEADERS["User-Agent"], locale="ar")
            page = ctx.new_page()
            page.on("request", lambda r: found.append(r.url) if VIDEO_URL_RE.match(r.url) else None)
            page.on("response", lambda r: found.append(r.url) if VIDEO_URL_RE.match(r.url) else None)
            page.goto(watch_url, wait_until="domcontentloaded", timeout=45000)
            for sel in (".vjs-big-play-button", "button[aria-label*='play' i]", "[class*='play']", "video"):
                try:
                    page.click(sel, timeout=1500)
                    break
                except Exception:
                    pass
            page.wait_for_timeout(wait_ms)
            for src in page.eval_on_selector_all(
                "video, source", "els => els.map(e => e.currentSrc || e.src).filter(Boolean)"
            ):
                if VIDEO_URL_RE.match(src):
                    found.append(src)
            browser.close()
    except Exception as exc:
        print(f"     [تحذير] فشل الالتقاط بالمتصفح {watch_url}: {exc}")
    return found


def resolve_video_url(watch_url: str) -> str | None:
    """يفتح صفحة الحلقة (وحتى 3 iframes) ويعيد أفضل رابط فيديو، أو None."""
    candidates: list[str] = []
    try:
        resp = safe_get(watch_url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
    except CloudflareRateLimitError:
        raise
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
                r = safe_get(frame_url, headers=headers, timeout=25)
                r.raise_for_status()
                r.encoding = r.apparent_encoding or "utf-8"
                candidates.extend(find_video_urls(r.text, frame_url))
            except CloudflareRateLimitError:
                raise
            except Exception as exc:
                print(f"     [تحذير] تعذر فتح iframe {frame_url}: {exc}")
            if candidates:
                break

    candidates = [u for u in dict.fromkeys(candidates) if len(u) >= MIN_VIDEO_URL_LEN]
    if not candidates:
        candidates = [
            u for u in dict.fromkeys(browser_sniff(watch_url)) if len(u) >= MIN_VIDEO_URL_LEN
        ]
    if not candidates:
        return None
    return sorted(candidates, key=video_rank)[0]


def should_sync_series(item: dict) -> bool:
    """في الطلب اليدوي نفحص TMDB المحدد وحده؛ وفي الجدولة نحترم إعدادات المزامنة."""
    if TARGET_TMDB_ID:
        return item.get("type") == "tv" and str(item.get("tmdb", "")) == TARGET_TMDB_ID
    return (
        item.get("type") == "tv"
        and item.get("sync_episodes", True) is not False
        and (
            str(item.get("tmdb", "")) in ALLOWED_SYNC_SERIES_IDS
            or item.get("sync_episodes") is True
        )
    )


def ordered_seasons(seasons: list[dict]) -> list[dict]:
    """يرتب المواسم رقمياً حتى يكون آخر موسم هو الأعلى رقماً لا آخر عنصر مدرج."""
    return sorted(seasons, key=lambda season: int(season.get("season_number", 1)))


def previous_season_global_max(seasons) -> int:
    """يستنتج فاصل الترقيم العالمي من روابط المواسم السابقة عند الحاجة."""
    nums = []
    for season in seasons[:-1]:
        for ep in season.get("episodes", []):
            num = extract_episode_number("", ep.get("page_url", ""))
            if num is not None:
                nums.append(num)
    return max(nums, default=0)


def write_new_episode_keys(keys: list[str]) -> None:
    """يكتب مفاتيح الحلقات الجديدة لخطوة الاستخراج في GitHub Actions عند ضبط المسار."""
    output = os.environ.get("NEW_EPISODE_KEYS_PATH")
    if not output:
        return
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keys, ensure_ascii=False) + "\n", encoding="utf-8")


def normalize_laroza_search_text(value: str) -> str:
    value = normalize_digits(unquote(value or ""))
    value = re.sub(r"\s+", " ", value).strip().lower()
    value = re.sub(r"[أإآٱ]", "ا", value)
    return value.replace("ـ", "")


def scrape_laroza_search_episodes(search_url, series_title, season_num, default_duration):
    """اقرأ صفحات بحث أحلى نصيب فقط، واتبع pagination المطابق لعبارة البحث."""
    parsed = urlparse(search_url)
    query = parse_qs(parsed.query)
    if ((parsed.hostname or "").lower() != "laroza-tv.monster"
            or parsed.path.lower() != "/search.php"
            or normalize_laroza_search_text(query.get("keywords", [""])[0])
            != normalize_laroza_search_text("احلى نصيب")):
        raise EpisodeListingUnavailableError("مصدر أحلى نصيب ليس رابط البحث المعتمد.")

    base = "https://laroza-tv.monster/search.php"
    pending = [base + "?" + urlencode({"keywords": "احلى نصيب", "page": 1})]
    seen_pages, found, seen_urls = set(), {}, set()
    max_pages = 30

    while pending and len(seen_pages) < max_pages:
        current = pending.pop(0)
        page_number = parse_qs(urlparse(current).query).get("page", ["1"])[0]
        canonical = base + "?" + urlencode({"keywords": "احلى نصيب", "page": page_number})
        if canonical in seen_pages:
            continue
        seen_pages.add(canonical)
        response = safe_get(canonical, headers=HEADERS, timeout=25)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or "utf-8"
        page_url = response.url or canonical
        soup = BeautifulSoup(response.text, "html.parser")

        # Pagination مقيد بنفس النطاق والمسار وعبارة البحث.
        for anchor in soup.select("a[href]"):
            target = urljoin(page_url, anchor.get("href", ""))
            tp, tq = urlparse(target), parse_qs(urlparse(target).query)
            if ((tp.hostname or "").lower() == "laroza-tv.monster"
                    and tp.path.lower() == "/search.php"
                    and normalize_laroza_search_text(tq.get("keywords", [""])[0])
                    == normalize_laroza_search_text("احلى نصيب")):
                nxt = tq.get("page", [""])[0]
                if nxt.isdigit() and 1 <= int(nxt) <= max_pages:
                    nxt_url = base + "?" + urlencode({"keywords": "احلى نصيب", "page": int(nxt)})
                    if nxt_url not in seen_pages and nxt_url not in pending:
                        pending.append(nxt_url)

        for anchor in soup.select("a[href]"):
            href = (anchor.get("href") or "").strip()
            if not href or href.startswith(("javascript:", "#")):
                continue
            target = urljoin(page_url, href)
            tp = urlparse(target)
            vids = parse_qs(tp.query).get("vid", [])
            if ((tp.hostname or "").lower() != "laroza-tv.monster"
                    or tp.path.lower() not in ("/video.php", "/play.php", "/watch.php")
                    or len(vids) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{5,64}", vids[0])
                    or target in seen_urls):
                continue
            seen_urls.add(target)
            node, number = anchor, None
            for _ in range(8):
                if node is None or getattr(node, "name", None) in ("body", "html"):
                    break
                block = " ".join(node.get_text(" ", strip=True).split())
                title = normalize_laroza_search_text(block)
                if "احلى" in title and "نصيب" in title:
                    match = re.search(r"(?:الحلقة|الحلقه)\s*[-_:：]?\s*(\d+)",
                                      normalize_digits(unquote(block)))
                    if not match:
                        match = re.search(r"(?:episode|ep)\s*[-_:：]?\s*(\d+)", title)
                    if match and not any(x in title for x in PROMO_MARKERS):
                        number = int(match.group(1))
                    break
                node = node.parent
            if number and number > 0:
                found.setdefault(number, target)

        print(f"     [بحث لاروزا] الصفحة {page_number}: {len(found)} حلقة حتى الآن.")

    if pending:
        raise EpisodeListingUnavailableError(f"تجاوز البحث الحد الآمن ({max_pages} صفحة).")
    if not found:
        raise EpisodeListingUnavailableError("لم يعثر البحث على حلقات أحلى نصيب.")
    numbers = sorted(found)
    missing = sorted(set(range(1, numbers[-1] + 1)) - set(numbers))
    if numbers[0] != 1 or numbers[-1] < 65 or missing:
        raise EpisodeListingUnavailableError(
            f"قائمة أحلى نصيب غير مكتملة؛ النطاق {numbers[0]}–{numbers[-1]}، الناقص: {missing}"
        )
    episodes = [{
        "episode_number": n,
        "title": f"{series_title} - الموسم {season_num} - الحلقة {n}",
        "duration": default_duration,
        "page_url": found[n],
    } for n in numbers]
    print(f"     [بحث لاروزا] {len(episodes)} حلقة متصلة: {numbers[0]}–{numbers[-1]}.")
    return episodes


def scrape_eishq_world_virtual(series_title, season_num, default_duration):
    """قارئ محدود بمسلسل عالم افتراضي على مصدر قصة عشق الذي تم التحقق منه."""
    source_url = "https://z.eishq.net/video/alam-eftrady-ep-01/"
    response = safe_get(source_url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    page_url = response.url or source_url
    parsed_page = urlparse(page_url)
    if (parsed_page.hostname or "").lower() != "z.eishq.net" or parsed_page.path.rstrip("/") != "/video/alam-eftrady-ep-01":
        raise EpisodeListingUnavailableError("مصدر قصة عشق أعاد توجيهاً خارج صفحة عالم افتراضي المعتمدة.")
    soup = BeautifulSoup(response.text, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if "عالم افتراضي" not in page_title or "الحلقة 1" not in page_title:
        raise EpisodeListingUnavailableError("عنوان صفحة قصة عشق لا يطابق مسلسل عالم افتراضي الحلقة 1.")
    found = {}
    for link in soup.select("a[href]"):
        full_url = urljoin(page_url, link.get("href", "").strip())
        parsed = urlparse(full_url)
        if (parsed.hostname or "").lower() != "z.eishq.net":
            continue
        match = re.fullmatch(r"/video/alam-eftrady-ep-(\d+)/?", parsed.path.lower())
        if not match:
            continue
        number = int(match.group(1))
        label = normalize_digits(link.get_text(" ", strip=True))
        if not re.search(rf"الحلقة\s*{number}\b", label):
            continue
        found[number] = {
            "episode_number": number,
            "title": f"{series_title} - الموسم {season_num} - الحلقة {number}",
            "duration": default_duration,
            "page_url": normalize_episode_page_url(full_url),
        }
    numbers = sorted(found)
    if numbers != list(range(1, len(numbers) + 1)) or len(numbers) < 7:
        raise EpisodeListingUnavailableError(
            f"قائمة قصة عشق غير مكتملة أو غير متصلة: {numbers}"
        )
    print(f"     [قصة عشق] عالم افتراضي: تم التحقق من الحلقات {numbers[0]}–{numbers[-1]}.")
    return [found[number] for number in numbers]



def scrape_3sk_trainee(series_title, season_num, default_duration):
    """قارئ مقيد بالموسم الثاني من المتدرب على فهرس 3sk-Qeseh."""
    if int(season_num) != 2:
        raise EpisodeListingUnavailableError(
            "مصدر 3sk المعتمد هنا مخصص للموسم الثاني من المتدرب فقط."
        )
    source_url = "https://3sk-qeseh.bond/category.php?cat=c%C4%B1rak"
    response = safe_get(source_url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    page_url = response.url or source_url
    parsed_page = urlparse(page_url)
    query = parse_qs(parsed_page.query)
    if (
        (parsed_page.hostname or "").lower() != "3sk-qeseh.bond"
        or parsed_page.path.lower() != "/category.php"
        or query.get("cat") != ["cırak"]
    ):
        raise EpisodeListingUnavailableError(
            "مصدر 3sk أعاد توجيهاً خارج فهرس المتدرب المعتمد."
        )
    soup = BeautifulSoup(response.text, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    page_text = soup.get_text(" ", strip=True)
    identity_text = f"{page_title} {page_text[:5000]}"
    if "المتدرب" not in identity_text or not re.search(r"الموسم\s*2", identity_text):
        raise EpisodeListingUnavailableError(
            "عنوان فهرس 3sk لا يثبت أنه خاص بالمتدرب الموسم الثاني."
        )

    found = {}
    for link in soup.select("a[href]"):
        full_url = urljoin(page_url, link.get("href", "").strip())
        parsed = urlparse(full_url)
        if (
            (parsed.hostname or "").lower() != "3sk-qeseh.bond"
            or parsed.path.lower() != "/watch.php"
        ):
            continue
        vids = parse_qs(parsed.query).get("vid", [])
        if len(vids) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{6,24}", vids[0]):
            continue

        label = normalize_digits(" ".join([
            link.get_text(" ", strip=True),
            link.get("title", ""),
            link.get("aria-label", ""),
        ]))
        number_matches = re.findall(r"الحلقة\s*(\d+)", label)
        if not (
            "المتدرب" in label
            and re.search(r"الموسم\s*2", label)
            and len(number_matches) == 1
        ):
            parent = link
            candidate = ""
            for _ in range(4):
                if parent.parent is None:
                    break
                parent = parent.parent
                candidate = normalize_digits(parent.get_text(" ", strip=True))
                candidate_numbers = re.findall(r"الحلقة\s*(\d+)", candidate)
                if (
                    "المتدرب" in candidate
                    and re.search(r"الموسم\s*2", candidate)
                    and len(candidate_numbers) == 1
                ):
                    label = candidate
                    number_matches = candidate_numbers
                    break
            else:
                continue
            if not number_matches or len(number_matches) != 1:
                continue
        if any(marker in label.lower() for marker in PROMO_MARKERS):
            continue
        number = int(number_matches[0])
        if number <= 0:
            continue
        found[number] = {
            "episode_number": number,
            "title": f"{series_title} - الموسم 2 - الحلقة {number}",
            "duration": default_duration,
            "page_url": full_url,
        }

    numbers = sorted(found)
    if numbers != list(range(1, len(numbers) + 1)) or len(numbers) < 10:
        raise EpisodeListingUnavailableError(
            f"قائمة 3sk للمتدرب غير مكتملة أو غير متصلة: {numbers}"
        )
    print(f"     [3sk] المتدرب الموسم 2: تم التحقق من الحلقات {numbers[0]}–{numbers[-1]}.")
    return [found[number] for number in numbers]

def scrape_ahwak_king(series_url, series_title, season_num, default_duration):
    """قارئ حلقات مخصص للكينج فقط؛ يقبل روابط watch.php?vid من صفحة الفهرس المعتمدة."""
    parsed = urlparse(series_url)
    query = parse_qs(parsed.query)
    if (
        (parsed.hostname or "").lower() != "ahwaktv.net"
        or parsed.path.lower() != "/view-serie.php"
        or "الكينج" not in normalize_digits(unquote(query.get("name", [""])[0]))
    ):
        raise EpisodeListingUnavailableError("رابط مصدر الكينج غير مطابق للصفحة المعتمدة.")

    response = safe_get(series_url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    page_url = response.url or series_url
    soup = BeautifulSoup(response.text, "html.parser")
    found = {}
    for anchor in soup.find_all("a", href=True):
        label = normalize_digits(" ".join(anchor.get_text(" ", strip=True).split()))
        target = urljoin(page_url, anchor.get("href", "").strip())
        parsed_target = urlparse(target)
        vids = parse_qs(parsed_target.query).get("vid", [])
        match = re.search(r"(?:الحلقة|حلقة)\s*[-_:：]?\s*(\d+)", label)
        if not match:
            match = re.search(r"(\d+)\s*حلقة", label)
        if (
            (parsed_target.hostname or "").lower() != "ahwaktv.net"
            or parsed_target.path.lower() != "/watch.php"
            or len(vids) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{5,32}", vids[0])
            or "الكينج" not in label
            or not match
        ):
            continue
        number = int(match.group(1))
        if number > 0:
            found.setdefault(number, {
                "episode_number": number,
                "title": f"{series_title} - الموسم {season_num} - الحلقة {number}",
                "duration": default_duration,
                "page_url": target,
            })
    numbers = sorted(found)
    if numbers != list(range(1, len(numbers) + 1)) or len(numbers) < 10:
        raise EpisodeListingUnavailableError(
            f"قائمة الكينج غير مكتملة أو غير متصلة؛ الحلقات المكتشفة: {numbers}"
        )
    print(f"     [اهواك] الكينج الموسم {season_num}: تم التحقق من {len(numbers)} حلقة متصلة.")
    return [found[number] for number in numbers]


def scrape_episodes(series_url, series_title, season_num, default_duration,
                    series_id="", episode_offset=0):
    if str(series_id) == "303324":
        return scrape_ahwak_king(series_url, series_title, season_num, default_duration)
    if str(series_id) == "278272" and int(season_num) == 2:
        return scrape_3sk_trainee(series_title, season_num, default_duration)
    if str(series_id) == "344149":
        return scrape_eishq_world_virtual(series_title, season_num, default_duration)
    if str(series_id) == "336153":
        return scrape_laroza_search_episodes(
            series_url, series_title, season_num, default_duration
        )
    resp = safe_get(series_url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")
    found: dict[int, dict] = {}
    # استخدم عنوان الصفحة النهائي عند حل الروابط النسبية؛ بعض صفحات Laroza تحوّل
    # من نطاق قديم إلى نطاق نشط مختلف.
    page_url = resp.url or series_url
    # بعض صفحات لاروزا تعرض جميع المواسم داخل HTML واحد. إذا وجدت الصفحة
    # أقساماً موسمية صريحة، لا نقرأ إلا القسم المطابق للموسم المطلوب؛ وإلا
    # ستُفسَّر حلقات المواسم السابقة على أنها حلقات الموسم الأخير.
    all_season_panels = soup.select("[data-season]")
    season_panels = [
        panel for panel in all_season_panels
        if panel.get("data-season") == str(season_num)
    ]
    if all_season_panels and not season_panels:
        print(
            f"     [تخطي آمن] لم يتم العثور على قسم الموسم {season_num} في {series_url}"
        )
        return []
    link_scope = season_panels[0] if season_panels else soup
    # بعض المصادر تعرض قائمة مسطحة بلا أقسام موسم. نسمح فقط بالعناوين
    # المعروفة وبأنماط slug الموثقة حتى لا نلتقط روابط مسلسلات مقترحة أخرى.
    allowed_slugs: tuple[str, ...] = ()
    host = (urlparse(page_url).hostname or "").lower()
    is_qeseh_flat = not season_panels and (
        host == "qeseh.net" or host.endswith(".qeseh.net")
    )
    is_3shq_flat = not season_panels and (
        host == "3shq.net" or host.endswith(".3shq.net")
    )
    is_kirmizi_flat = not season_panels and any(
        host == suffix or host.endswith("." + suffix)
        for suffix in KIRMIZI_HOST_SUFFIXES
    )
    is_qask_flat = not season_panels and (
        host == "q-ask.video" or host.endswith(".q-ask.video")
    )
    # MyCima قد يحوّل صفحة الفهرس إلى النطاق canonical mycinema.top.
    # نسمح بالنطاقين لهذا المسلسل وحده؛ وتبقى روابط الحلقات محصورة في
    # watch.php?vid مع نص عنوان «الفرنساوي» ورقم حلقة واضح.
    is_mycima_flat = (
        not season_panels
        and host in {"mycimashow.online", "mycinema.top"}
    )
    # أحلى نصيب قد يعرض بطاقات لاروزا داخل قسم data-season؛
    # لا نشترط غياب أقسام المواسم لتفعيل قارئ بطاقات ls-card.
    is_laroza_flat = any(
        host == suffix or host.endswith("." + suffix)
        for suffix in LAROZA_HOST_SUFFIXES
    ) and str(series_id) in LAROZA_FLAT_SERIES
    index_vids = parse_qs(urlparse(page_url).query).get("vid", [])
    is_laroza_episode_index = (
        str(series_id) == "336153"
        and host == "laroza-tv.monster"
        and urlparse(page_url).path.lower() == "/video.php"
        and index_vids == ["61e04fbe5"]
    )
    kirmizi_slug = ""
    if is_kirmizi_flat:
        parts = [part for part in urlparse(page_url).path.split("/") if part]
        if len(parts) == 2 and parts[0].lower() == "series":
            kirmizi_slug = parts[1].lower()
        if not re.fullmatch(r"[a-z0-9-]+", kirmizi_slug):
            print(f"     [تخطي آمن] تعذر تحديد slug مسلسل قرمزي: {page_url}")
            return []
    if not season_panels:
        if is_qeseh_flat:
            path_parts = [p for p in urlparse(page_url).path.split("/") if p]
            page_slug = path_parts[-1].lower() if path_parts else ""
            allowed_slugs = QESSEH_EPISODE_SLUGS.get(str(series_id), (page_slug,))
        elif is_3shq_flat:
            # صفحة 3shq تعرض حلقات المسلسل في قائمة مسطحة، وروابطها
            # تحتوي عادةً على «الحلقة-N» بالعربية أو على episode-N.
            allowed_slugs = ()
        elif is_kirmizi_flat:
            # روابط قرمزي يجب أن تطابق slug صفحة المسلسل حرفياً.
            allowed_slugs = ()
        elif is_laroza_flat:
            # صفحة أحلى نصيب تعرض بطاقات ls-card مسطحة؛ نتحقق من رقم الموسم داخل كل بطاقة.
            pass
        elif is_laroza_episode_index:
            # صفحة حلقة محددة تعرض فهرس الموسم كاملاً بروابط «رقم حلقة».
            pass
        elif is_mycima_flat:
            if str(series_id) not in MYCIMA_SERIES_IDS:
                print(f"     [تخطي آمن] صفحة MyCima غير معرّفة لهذا المسلسل: {page_url}")
                return []
            # صفحة الفرنساوي تضع روابط الحلقات داخل .Tab .tabcontent فقط.
            # عزل هذا القسم يمنع التقاط حلقات الأعمال المقترحة أسفل الصفحة.
            mycima_episode_panel = soup.select_one(".Tab .tabcontent")
            if mycima_episode_panel is None:
                raise EpisodeListingUnavailableError(
                    "لم يظهر قسم حلقات MyCima المتوقع .Tab .tabcontent."
                )
            link_scope = mycima_episode_panel
        elif is_qask_flat:
            path_parts = [p for p in urlparse(page_url).path.split("/") if p]
            if str(series_id) not in QASK_SERIES_IDS or not (
                len(path_parts) == 2 and path_parts[0].lower() == "series"
            ):
                print(f"     [تخطي آمن] صفحة q-ask غير معرّفة لهذا المسلسل: {page_url}")
                return []
        elif str(series_id) not in FLAT_AKWAM_SERIES or not (
            host == "akwam.ss" or host.endswith(".akwam.ss")
        ):
            print(
                f"     [تخطي آمن] الصفحة لا تحتوي على قسم موسم مدعوم: {page_url}"
            )
            return []
    for link in link_scope.find_all("a", href=True):
        href = link.get("href", "").strip()
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue
        full_url = urljoin(page_url, href)
        parsed_path = urlparse(full_url).path.lower()
        raw_text = " ".join(link.get_text(" ", strip=True).split())
        decoded_path = unquote(parsed_path).lower()
        laroza_card = None
        if is_laroza_episode_index:
            parsed_link = urlparse(full_url)
            link_vids = parse_qs(parsed_link.query).get("vid", [])
            if (
                (parsed_link.hostname or "").lower() != "laroza-tv.monster"
                or parsed_path != "/video.php"
                or len(link_vids) != 1
                or not re.fullmatch(r"[A-Za-z0-9_-]{5,32}", link_vids[0])
            ):
                continue
        if is_laroza_flat:
            laroza_card = link.find_parent("article", class_="ls-card")
            if not laroza_card or not laroza_card.get("data-episode", "").isdigit():
                continue
            season_label = laroza_card.select_one(".ls-episode-season-label")
            season_match = re.search(
                r"الموسم\s*(\d+)",
                normalize_digits(season_label.get_text(" ", strip=True)) if season_label else "",
            )
            if not season_match or int(season_match.group(1)) != int(season_num):
                continue
            if parsed_path != "/video.php" or not parse_qs(urlparse(full_url).query).get("vid"):
                continue
        if allowed_slugs and not any(
            re.search(rf"(?:^|/){re.escape(slug)}-(?:episode|ep)-\d+", decoded_path)
            for slug in allowed_slugs
        ):
            continue
        if any(marker in f"{raw_text} {full_url}".lower() for marker in PROMO_MARKERS):
            continue
        if is_mycima_flat:
            parsed_link = urlparse(full_url)
            if (parsed_link.hostname or "").lower() != "mycinema.top":
                continue
            if parsed_path != "/watch.php" or not parse_qs(parsed_link.query).get("vid"):
                continue
            if str(series_id) not in MYCIMA_SERIES_IDS:
                continue
            # الرابط موجود داخل قسم حلقات الفرنساوي المعزول .Tab .tabcontent.
            # نص الرابط نفسه يكون «الحلقة N» دون اسم المسلسل.
            source_num = extract_episode_number(raw_text, full_url)
            if source_num is None:
                continue
        elif not (
            is_laroza_flat
            or is_laroza_episode_index
            or "/watch/" in parsed_path
            or "/episode/" in parsed_path
            or "episode" in parsed_path
            or "الحلقة" in normalize_digits(raw_text)
            or "الحلقة" in normalize_digits(full_url)
            or "الحلقة" in decoded_path
        ):
            continue
        if is_mycima_flat:
            pass  # تم استخراج رقم الحلقة من نص الرابط أعلاه.
        elif is_kirmizi_flat:
            source_num = extract_kirmizi_episode_number(full_url, kirmizi_slug)
        elif is_qask_flat:
            # /video-cirak-e01/ للموسم الأول و /video-cirak-s02-e01/ للثاني.
            qask_slug = QASK_SERIES_IDS[str(series_id)]
            match = re.fullmatch(
                rf"/video-{re.escape(qask_slug)}-(?:s(\d+)-)?e(\d+)/?",
                parsed_path,
            )
            if not match:
                continue
            source_season = int(match.group(1) or 1)
            if source_season != int(season_num):
                continue
            source_num = int(match.group(2))
        elif is_laroza_episode_index:
            # نص الرابط في الفهرس يأتي بصيغة «1 حلقة» أو «الحلقة 1».
            match = re.fullmatch(
                r"(?:(?:الحلقة|حلقة)\s*(\d+)|(\d+)\s*حلقة)",
                normalize_digits(raw_text),
            )
            if not match:
                continue
            source_num = int(match.group(1) or match.group(2))
        elif is_laroza_flat:
            # في بطاقات لاروزا، data-episode هو المصدر الموثوق للرقم؛
            # رابط video.php?vid لا يحمل رقم الحلقة بالضرورة.
            source_num = int(laroza_card.get("data-episode", "0"))
        else:
            source_num = extract_episode_number(raw_text, full_url)
        if source_num is None:
            continue
        # صفحات qeseh المسطحة ترقم الحلقات عبر المواسم. حوّل إلى رقم محلي
        # للموسم الجاري، واستبعد روابط المواسم السابقة.
        if is_qeseh_flat:
            if source_num <= episode_offset:
                continue
            ep_num = source_num - episode_offset
        else:
            ep_num = source_num
        if ep_num in found:
            continue
        full_url = normalize_episode_page_url(full_url)
        found[ep_num] = {
            "episode_number": ep_num,
            "title": f"{series_title} - الموسم {season_num} - الحلقة {ep_num}",
            "duration": default_duration,
            "page_url": full_url,
        }
    if is_laroza_episode_index:
        required_numbers = set(range(1, 66))
        missing_numbers = sorted(required_numbers - set(found))
        if missing_numbers:
            raise EpisodeListingUnavailableError(
                f"فهرس أحلى نصيب غير مكتمل؛ الحلقات الناقصة: {missing_numbers}"
            )
        print(
            f"     [فهرس لاروزا] أحلى نصيب، الموسم {season_num}: "
            f"{len(found)} رابط حلقة، وتم التحقق من الحلقات 1–65."
        )
    if is_laroza_flat:
        card_count = len(soup.select("article.ls-card"))
        if card_count == 0:
            title = soup.title.get_text(" ", strip=True) if soup.title else ""
            headers = getattr(resp, "headers", {}) or {}
            content_type = headers.get("Content-Type", headers.get("content-type", "غير متاح"))
            status = getattr(resp, "status_code", "غير متاح")
            body_size = len(resp.text.encode("utf-8", errors="replace"))
            print(
                f"     [تشخيص لاروزا] لم تظهر بطاقات الحلقات. HTTP={status}، "
                f"الرابط النهائي={page_url}، حجم HTML={body_size} بايت، "
                f"العنوان={title!r}، عدد البطاقات={card_count}."
            )
            raise EpisodeListingUnavailableError(
                "لم تُعرض بطاقات article.ls-card؛ أُوقف اعتماد الصفحة كقائمة حلقات."
            )
        print(
            f"     [تشخيص لاروزا] المسلسل {series_id}، الموسم {season_num}: "
            f"{card_count} بطاقة، {len(found)} حلقة مقبولة."
        )
    return [found[num] for num in sorted(found.keys())]


def main() -> None:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"لم يتم العثور على الملف: {DATA_FILE}")
    series_list = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    original_count = len(series_list)
    if TARGET_TMDB_ID:
        matches = [item for item in series_list if item.get("type") == "tv" and str(item.get("tmdb", "")) == TARGET_TMDB_ID]
        if len(matches) != 1:
            raise SystemExit(f"Targeted sync requires exactly one TV record for TMDB {TARGET_TMDB_ID}; found {len(matches)}. No data was changed.")
        print(f"[تشغيل مقيّد] سيتم فحص مسلسل TMDB {TARGET_TMDB_ID} وحده.")
    has_changes = False
    new_task_keys: list[str] = []
    write_new_episode_keys([])
    for item in series_list:
        if not should_sync_series(item):
            continue
        series_url = item.get("series_page_url")
        series_title = item.get("title", "مسلسل")
        seasons = item.get("seasons", [])
        if not series_url or not seasons:
            continue
        seasons_in_order = ordered_seasons(seasons)
        target_season = seasons_in_order[-1]
        season_num = target_season.get("season_number", 1)
        episodes = target_season.setdefault("episodes", [])
        default_duration = episodes[-1].get("duration", "42:00") if episodes else "42:00"
        existing_numbers = {ep.get("episode_number") for ep in episodes}
        existing_urls = {ep.get("page_url") for ep in episodes}
        series_id = str(item.get("tmdb", ""))
        episode_offset = previous_season_global_max(seasons_in_order)
        try:
            # لو للموسم الأخير رابط صفحة خاص به (season_page_url) نستخدمه بدل رابط المسلسل
            scrape_url = (series_url if series_id == "336153" else (target_season.get("season_page_url") or series_url))
            scraped = scrape_episodes(
                scrape_url, series_title, season_num, default_duration,
                series_id=series_id, episode_offset=episode_offset,
            )
        except CloudflareRateLimitError as exc:
            print(f"[إيقاف حماية] {exc}")
            print("[إيقاف آمن] لن تُفحص بقية المسلسلات في هذه الجولة لتجنب توسيع الحظر.")
            return
        except EpisodeListingUnavailableError as exc:
            print(f"[تعذر التحقق] ({series_title}): {exc}")
            continue
        except Exception as exc:
            print(f"[تخطي آمن] تعذر فحص ({series_title}): {exc}")
            continue
        new_items = get_new_episodes(scraped, existing_numbers, existing_urls)

        # يُحفظ page_url دائماً كرابط الصفحة الأصلي في series_list.json؛
        # وتُحفظ الروابط المباشرة المؤقتة في channels/links.json عبر batch_extract.py.
        for ep in new_items:
            print(f"     [صفحة الحلقة] الحلقة {ep['episode_number']}: {ep['page_url']}")

        if new_items:
            print(f"[مكتشف] يوجد {len(new_items)} حلقة جديدة لـ ({series_title}): "
                  f"{[e['episode_number'] for e in new_items]}")
            if not DRY_RUN:
                episodes.extend(new_items)
                episodes.sort(key=lambda x: x.get("episode_number", 0))
                has_changes = True
                if series_id:
                    new_task_keys.extend(
                        f"tv_{series_id}_s{season_num}_e{ep['episode_number']}"
                        for ep in new_items
                    )
        else:
            print(f"[مستقر] لا توجد حلقات جديدة لـ ({series_title}).")
    if DRY_RUN:
        print("[وضع المعاينة DRY_RUN=True] لم يتم تعديل channels/series_list.json.")
        return
    if has_changes:
        safe_save(DATA_FILE, series_list, original_count)
        write_new_episode_keys(new_task_keys)
        print("[نجاح] تم تحديث channels/series_list.json بأمان.")
    else:
        write_new_episode_keys([])
        print("[لا تغيير] لم تتم إضافة حلقات جديدة.")


if __name__ == "__main__":
    main()
