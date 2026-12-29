from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# عند تشغيل الملف مباشرةً، أضف جذر المستودع كي تُحلّ حزمة scripts بشكل صحيح.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.sync_episodes import (
    CloudflareRateLimitError,
    EpisodeListingUnavailableError,
    get_new_episodes,
    ordered_seasons,
    previous_season_global_max,
    safe_save,
)

DATA_FILE = Path("channels/series_list.json")
PREVIEW_FILE = Path("manual_episode_preview.json")



def generic_scrape_episodes(series_url: str, series_title: str, season_num: int,
                            default_duration: str) -> list[dict]:
    """اكتشاف عام لقوائم الحلقات اعتماداً على دلالات HTML، دون قواعد مرتبطة بموقع."""
    import html as html_lib
    import re
    from urllib.parse import unquote, urljoin, urlparse
    import requests
    from bs4 import BeautifulSoup

    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/126.0.0.0 Safari/537.36"),
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    }
    parsed_request_url = urlparse(series_url)
    is_dimakids = (parsed_request_url.hostname or "").lower() in {
        "dimakids.com", "www.dimakids.com"
    }
    if is_dimakids:
        # GitHub Actions cannot read DimaKids directly (HTTP 403). Fetch the
        # public page through the read-only, DimaKids-host-restricted Worker route.
        from urllib.parse import quote
        proxy_url = (
            "https://azan-extractor-preview.salati-little.workers.dev/"
            "fetch-dimakids-listing?url=" + quote(series_url, safe="")
        )
        proxy_response = requests.get(proxy_url, headers=headers, timeout=45)
        if proxy_response.status_code != 200:
            raise EpisodeListingUnavailableError(
                "تعذر جلب صفحة DimaKids عبر وسيط القراءة الآمن "
                f"(HTTP {proxy_response.status_code})."
            )
        try:
            proxy_data = proxy_response.json()
        except ValueError as exc:
            raise EpisodeListingUnavailableError(
                "أعاد وسيط DimaKids استجابة غير مفهومة."
            ) from exc
        if not proxy_data.get("ok") or not isinstance(proxy_data.get("html"), str):
            raise EpisodeListingUnavailableError(
                "تعذر قراءة HTML من صفحة DimaKids؛ لم تُنشأ معاينة تخمينية."
            )
        response = requests.Response()
        response.status_code = 200
        response.url = proxy_data.get("page_url") or series_url
        response._content = proxy_data["html"].encode("utf-8")
        response.encoding = "utf-8"
    else:
        response = requests.get(series_url, headers=headers, timeout=30)
    if response.status_code == 429:
        raise EpisodeListingUnavailableError(
            "المصدر أعاد HTTP 429؛ أُوقف الطلب دون إعادة المحاولة."
        )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    page_url = response.url or series_url
    page_parsed = urlparse(page_url)
    page_host = (page_parsed.hostname or "").lower()
    page_parts = [part for part in page_parsed.path.split("/") if part]
    is_krmzi_flat = (
        page_host == "krmzi.org"
        and len(page_parts) == 2
        and page_parts[0].lower() == "series"
    )
    krmzi_slug = unquote(page_parts[1]).lower() if is_krmzi_flat else ""
    soup = BeautifulSoup(response.text, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    normalized_title = re.sub(r"\s+", " ", series_title).strip().casefold()
    title_words = {
        w for w in re.findall(r"[\w\u0600-\u06ff]+", normalized_title)
        if len(w) > 1 and w not in {"مسلسل", "series", "الموسم"}
    }

    def clean(value):
        value = html_lib.unescape(unquote(str(value or "")))
        value = value.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
        return re.sub(r"\s+", " ", value).strip()

    def episode_number(text, url, attrs_text=""):
        combined = clean(" ".join((text, url, attrs_text))).casefold()
        if re.search(r"(?:إعلان|اعلان|trailer|promo|fragman|teaser)", combined):
            return None
        patterns = (
            r"(?:الحلقة|الحلقه|حلقة)\s*[-_:：#]?\s*(\d{1,4})",
            r"\b(?:episode|epis|ep)\s*[-_.:# ]?\s*(\d{1,4})\b",
            r"(?:^|[/_-])(?:episode|ep)[-_/]?(\d{1,4})(?:[/_.-]|$)",
        )
        hits = []
        for pattern in patterns:
            hits.extend(int(m) for m in re.findall(pattern, combined, re.I))
        hits = [n for n in hits if n > 0]
        return hits[0] if len(set(hits)) == 1 else None

    def season_number(text):
        m = re.search(r"(?:الموسم|season|س|م)\s*[-_/：:#]?\s*(\d{1,2})", clean(text), re.I)
        return int(m.group(1)) if m else None

    # ابحث أولاً عن حاويات موسم معلنة دلالياً؛ لا تخلط مواسم متعددة.
    season_containers = []
    for node in soup.select("[data-season], [data-season-number], [id*='season' i], "
                            "[class*='season' i], [aria-label*='season' i]"):
        marker = " ".join(str(node.get(k, "")) for k in
                          ("data-season", "data-season-number", "id", "class", "aria-label"))
        sn = season_number(marker) or season_number(node.get_text(" ", strip=True)[:300])
        if ((season_num is None and sn is not None) or
                (season_num is not None and sn == season_num)) and node not in season_containers:
            season_containers.append(node)

    # استثناء محصور بصفحة بن 10 الكلاسيكي على كرتوني ورقم TMDB 4686.
    # روابط المصدر تحمل الجزء والحلقة في المسار: /watch/ben-10/{part}-{episode}/.
    is_ben10_classic_kartoney = (
        page_host in {"kartoney.com", "www.kartoney.com"}
        and page_parsed.path.rstrip("/").lower() == "/cartoon/ben-10"
        and os.environ.get("TMDB_ID", "").strip() == "4686"
    )

    # اجمع الروابط المرشحة ثم قيّم أقرب حاوية مشتركة لتجنب روابط المقترحات.
    anchors = soup.select("a[href]")
    candidates = []
    for a in anchors:
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        target = urljoin(page_url, href)
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https"):
            continue
        label = clean(" ".join((a.get_text(" ", strip=True), a.get("title", ""),
                                a.get("aria-label", ""))))
        attrs = " ".join(str(a.get(k, "")) for k in
                         ("data-episode", "data-number", "data-title", "class", "id"))
        if is_dimakids:
            target_parsed = urlparse(target)
            source_path = unquote(parsed_request_url.path)
            target_path = unquote(target_parsed.path)
            # DimaKids may use a different slug for the series page and episode
            # pages. Match the stable numeric series ID embedded in both paths,
            # not the human-readable slug. Require exactly one source ID and a
            # terminal numeric episode-page ID to avoid guessed URL families.
            source_ids = set(re.findall(r"(?<!\d)(\d{6,})(?!\d)", source_path))
            series_id = next(iter(source_ids)) if len(source_ids) == 1 else None
            same_series_path = bool(
                series_id
                and re.fullmatch(
                    r".*[-_]" + re.escape(series_id) + r"[-_]\d+\.html",
                    target_path,
                    re.I,
                )
            )
            if (
                (target_parsed.hostname or "").lower() not in {"dimakids.com", "www.dimakids.com"}
                or target_path == source_path
                or not same_series_path
            ):
                continue
            number = episode_number(label, "", attrs)
            if number is None:
                raw_number = a.get("data-episode") or a.get("data-number")
                if str(raw_number or "").isdigit():
                    number = int(raw_number)
            if number is None:
                continue
            season_hint = season_number(" ".join((label, attrs)))
        elif is_ben10_classic_kartoney:
            target_parsed = urlparse(target)
            ben10_match = re.fullmatch(
                r"/watch/ben-10/([1-3])-(\d+)/?",
                unquote(target_parsed.path).lower(),
            )
            if (target_parsed.hostname or "").lower() not in {"kartoney.com", "www.kartoney.com"} or not ben10_match:
                continue
            season_hint = int(ben10_match.group(1))
            number = int(ben10_match.group(2))
            if not 1 <= number <= 13:
                continue
        elif is_krmzi_flat:
            target_parsed = urlparse(target)
            decoded_target_path = unquote(target_parsed.path).lower()
            krmzi_match = re.fullmatch(
                rf"/episode/{re.escape(krmzi_slug)}-الحلقة-(\d+)/?",
                decoded_target_path,
            )
            if (target_parsed.hostname or "").lower() != page_host or not krmzi_match:
                continue
            number = int(krmzi_match.group(1))
            season_hint = None
        else:
            number = episode_number(label, target, attrs)
            if number is None:
                continue
            season_hint = season_number(" ".join((label, attrs, target)))
        if season_hint is None:
            for parent in list(a.parents)[:8]:
                marker = " ".join(
                    str(parent.get(k, "")) for k in
                    ("data-season", "data-season-number", "id", "class", "aria-label")
                )
                headings = " ".join(
                    h.get_text(" ", strip=True)
                    for h in parent.find_all(["h2", "h3", "h4"], limit=2)
                )
                season_hint = season_number(marker + " " + headings)
                if season_hint is not None:
                    break
        candidates.append((a, target, number, label, attrs, season_hint))

    if not candidates:
        raise EpisodeListingUnavailableError(
            "لم تُكتشف روابط حلقات مرقمة بوضوح في HTML؛ لم يتم إنشاء معاينة تخمينية."
        )

    def container_score(node, rows):
        text = clean(node.get_text(" ", strip=True)[:5000]).casefold()
        words = set(re.findall(r"[\w\u0600-\u06ff]+", text))
        overlap = len(title_words & words)
        heading_text = " ".join(h.get_text(" ", strip=True) for h in
                                node.find_all(["h1", "h2", "h3", "h4"], limit=8))
        heading_match = bool(title_words and
                             len(title_words & set(re.findall(r"[\w\u0600-\u06ff]+",
                                                               clean(heading_text).casefold()))) >= 1)
        numbers = {row[2] for row in rows}
        continuity = len(numbers & set(range(min(numbers), max(numbers) + 1))) if numbers else 0
        promo = any(x in text for x in ("اعلانات", "إعلانات", "مقترح", "قد يعجبك", "related"))
        semantic = " ".join(str(node.get(k, "")) for k in ("id", "class", "role")).casefold()
        semantic_bonus = int(any(word in semantic for word in
                                  ("episode", "episodes", "الحلق", "season", "tab", "list")))
        # فضّل الحاوية الأقرب لقائمة الحلقات؛ body لا يفوز لمجرد أنه يحتوي روابط أكثر.
        return (int(heading_match), overlap, semantic_bonus, continuity,
                len(numbers), -len(text), -int(promo))

    scopes = []
    if is_ben10_classic_kartoney:
        by_part = {}
        for row in candidates:
            part = row[5]
            by_part.setdefault(part, set()).add(row[2])
        if set(by_part) != {1, 2, 3} or any(
            numbers != set(range(1, 14)) for numbers in by_part.values()
        ):
            raise EpisodeListingUnavailableError(
                "قوائم بن 10 على كرتوني لا تطابق الأجزاء الثلاثة المكتملة؛ أوقفنا المعاينة."
            )
        scopes.append((soup, candidates))
    elif season_containers:
        if season_num is None:
            rows = [row for row in candidates
                    if any(panel in row[0].parents for panel in season_containers)]
            if rows:
                scopes.append((soup, rows))
        else:
            for panel in season_containers:
                rows = [row for row in candidates if panel in row[0].parents]
                if rows:
                    scopes.append((panel, rows))
    else:
        # لا توجد حاوية موسم: ابحث عن أقرب سلف يجمع عدة روابط حلقات.
        scored = {}
        for row in candidates:
            a = row[0]
            for parent in list(a.parents)[:7]:
                if getattr(parent, "name", None) in ("body", "html"):
                    continue
                key = id(parent)
                scored.setdefault(key, [parent, []])[1].append(row)
        for node, rows in scored.values():
            unique = {r[2] for r in rows}
            if len(unique) >= 3:
                scopes.append((node, rows))

    minimum_episodes = 2 if is_krmzi_flat else 3
    if is_krmzi_flat and candidates:
        # krmzi.org يدرج حلقات المسلسل مباشرةً تحت /episode/{series-slug}-الحلقة-N.
        # نقبل حلقتين فقط لهذا النمط الدقيق؛ لا نخفّض حد الثقة لبقية المواقع.
        scopes.append((soup, candidates))

    if not scopes:
        # تشخيص محدود لمعاينة بن 10 على كرتوني فقط؛ لا يغيّر بيانات التطبيق.
        parsed_source = urlparse(page_url)
        is_ben10_kartoney = (
            (parsed_source.hostname or "").lower() in {"kartoney.com", "www.kartoney.com"}
            and parsed_source.path.rstrip("/").lower() == "/cartoon/ben-10"
            and os.environ.get("TMDB_ID", "").strip() == "68295"
        )
        if is_ben10_kartoney:
            candidate_report = []
            for a, target, number, label, attrs, season_hint in candidates:
                ancestry = []
                for parent in list(a.parents)[:7]:
                    if getattr(parent, "name", None) in ("body", "html"):
                        break
                    ancestry.append({
                        "tag": parent.name,
                        "id": str(parent.get("id", ""))[:160],
                        "class": " ".join(parent.get("class", []))[:240]
                            if isinstance(parent.get("class", []), list)
                            else str(parent.get("class", ""))[:240],
                        "data_season": str(parent.get("data-season", ""))[:80],
                        "data_season_number": str(parent.get("data-season-number", ""))[:80],
                        "heading": clean(" ".join(
                            h.get_text(" ", strip=True)
                            for h in parent.find_all(["h2", "h3", "h4"], limit=2)
                        ))[:180],
                    })
                candidate_report.append({
                    "episode_number": number,
                    "label": label[:240],
                    "url": target,
                    "anchor_attributes": attrs[:240],
                    "season_hint": season_hint,
                    "parents": ancestry,
                })
            diagnostic = {
                "diagnostic_only": True,
                "tmdb_id": "68295",
                "title": series_title,
                "source_url": page_url,
                "candidate_count": len(candidate_report),
                "candidate_links": candidate_report,
                "write_changes": False,
                "note": "تشخيص DOM فقط؛ لم تُنشأ حلقات ولم تُعدّل بيانات التطبيق.",
            }
            PREVIEW_FILE.write_text(
                json.dumps(diagnostic, ensure_ascii=False, indent=2) + "\\n",
                encoding="utf-8",
            )
            print("[تشخيص بن 10] " + json.dumps(diagnostic, ensure_ascii=False))
        raise EpisodeListingUnavailableError(
            f"تم العثور على {len(candidates)} رابطاً مرشحاً، لكن لم تظهر مجموعة حلقات موثوقة."
        )

    # أزل تكرار الحاويات المتداخلة، ثم اختر المجموعة الأعلى دلالة.
    ranked = []
    for node, rows in scopes:
        unique = {r[2] for r in rows}
        if len(unique) < minimum_episodes:
            continue
        ranked.append((container_score(node, rows), node, rows))
    if not ranked:
        raise EpisodeListingUnavailableError("مجموعة الحلقات المكتشفة أصغر من الحد الآمن (3).")
    ranked.sort(key=lambda item: item[0], reverse=True)
    best_score, best_node, best_rows = ranked[0]
    best_numbers = sorted({r[2] for r in best_rows})
    if len(best_numbers) < minimum_episodes:
        raise EpisodeListingUnavailableError("لم تتأكد مجموعة حلقات كافية.")
    # إذا كانت الصفحة تعرض مواسم متعددة ولا يوجد حاوية للموسم المطلوب، لا نخلطها.
    if not season_containers and season_num is not None:
        page_season = season_number(page_title)
        if page_season and page_season != season_num:
            raise EpisodeListingUnavailableError(
                f"عنوان الصفحة يشير إلى الموسم {page_season} وليس الموسم {season_num}."
            )

    found = {}
    for a, target, number, label, attrs, season_hint in best_rows:
        key = (season_hint, number) if season_hint is not None else (None, number)
        if key in found:
            continue
        episode = {
            "episode_number": number,
            "title": label or f"{series_title} - الحلقة {number}",
            "duration": default_duration,
            "page_url": target,
        }
        if season_hint is not None:
            episode["season_number"] = season_hint
        found[key] = episode
    result = sorted(
        found.values(),
        key=lambda ep: (int(ep.get("season_number", 0)), int(ep["episode_number"]))
    )
    # الثقة تعتمد على تجمع روابط مرقمة ضمن حاوية واحدة؛ الفجوات تعرض في التقرير ولا تُملأ.
    if len(result) < minimum_episodes:
        raise EpisodeListingUnavailableError("تعذر التحقق من قائمة حلقات متماسكة.")
    print(
        f"     [المستخرج العام] "
        f"{'جميع المواسم' if season_num is None else 'الموسم ' + str(season_num)}: "
        f"{len(result)} رابط حلقة مرشح."
    )
    return result



def main() -> None:
    tmdb_id = os.environ.get("TMDB_ID", "").strip()
    if not tmdb_id.isdigit() or int(tmdb_id) <= 0:
        raise SystemExit("خطأ: أدخل TMDB ID رقميًا وصحيحًا.")

    series_url_input = os.environ.get("SERIES_URL", "").strip()
    series_title_input = os.environ.get("SERIES_TITLE", "").strip()
    raw_season_map = os.environ.get("SEASON_MAP", "").strip()
    dry_run = os.environ.get("WRITE_CHANGES", "false").strip().lower() not in {
        "1", "true", "yes", "on"
    }

    try:
        season_map_raw = json.loads(raw_season_map)
        season_map = {
            int(k): int(v) for k, v in season_map_raw.items()
            if str(k).isdigit() and int(k) > 0 and int(v) > 0
        }
    except Exception as exc:
        raise SystemExit("تعذر قراءة خريطة مواسم TMDB؛ أوقفنا المعاينة دون حفظ.") from exc
    if not season_map or sorted(season_map) != list(season_map):
        raise SystemExit("لم تصل خريطة مواسم صحيحة من TMDB؛ أوقفنا المعاينة دون حفظ.")
    season_map = dict(sorted(season_map.items()))
    total_tmdb_episodes = sum(season_map.values())

    if not DATA_FILE.exists():
        raise SystemExit(f"لم يُعثر على الملف: {DATA_FILE}")

    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit("قائمة المسلسلات غير صالحة.")
    original_count = len(data)

    matches = [
        item for item in data
        if str(item.get("tmdb", "")).strip() == tmdb_id
    ]
    if len(matches) > 1:
        raise SystemExit(
            f"إيقاف آمن: TMDB {tmdb_id} له أكثر من سجل في القائمة؛ "
            "لم تُعدّل البيانات."
        )

    is_new_series = len(matches) == 0
    if is_new_series:
        if not series_url_input or not series_title_input:
            raise SystemExit(
                "المسلسل غير مسجل بعد. أرسل SERIES_URL وSERIES_TITLE مع رقم TMDB."
            )
        item = {
            "series_id": tmdb_id,
            "title": series_title_input,
            "tmdb": int(tmdb_id),
            "type": "tv",
            "series_page_url": series_url_input,
            "seasons": [],
        }
    else:
        item = matches[0]
        if item.get("type") != "tv":
            raise SystemExit("إيقاف آمن: رقم TMDB المحدد ليس لمسلسل.")
        if series_url_input:
            item["series_page_url"] = series_url_input
        if series_title_input:
            item["title"] = series_title_input

    series_url = item.get("series_page_url")
    seasons = item.get("seasons")
    if not series_url:
        raise SystemExit("أدخل رابط صفحة المسلسل.")
    if not isinstance(seasons, list):
        seasons = []
        item["seasons"] = seasons

    by_season = {}
    for season in seasons:
        try:
            number = int(season.get("season_number"))
        except (TypeError, ValueError):
            continue
        if number in by_season:
            raise SystemExit(f"إيقاف آمن: الموسم {number} مكرر في بيانات المسلسل.")
        if not isinstance(season.get("episodes"), list):
            raise SystemExit(f"إيقاف آمن: قائمة حلقات الموسم {number} غير صالحة.")
        by_season[number] = season

    for number in season_map:
        if number not in by_season:
            season = {"season_number": number, "episodes": []}
            seasons.append(season)
            by_season[number] = season

    existing_numbers = {
        number: {
            int(ep.get("episode_number")) for ep in by_season[number].get("episodes", [])
            if str(ep.get("episode_number", "")).isdigit()
        }
        for number in season_map
    }
    existing_urls = {
        ep.get("page_url")
        for season in seasons
        for ep in season.get("episodes", [])
        if ep.get("page_url")
    }

    try:
        # DimaKids and other sources use the same semantic episode-list parser.
        # DimaKids HTML is fetched through the read-only Worker proxy above.
        scraped = generic_scrape_episodes(
            series_url, item.get("title", "مسلسل"), None, "42:00"
        )
    except (CloudflareRateLimitError, EpisodeListingUnavailableError) as exc:
        raise SystemExit(f"توقف آمن: {exc}") from exc

    # بعض مواقع المشاهدة تعرض ترقيمًا متصلاً عبر المواسم؛
    # نعيد تحويل الرقم الإجمالي إلى رقم الموسم والحلقة وفق خريطة TMDB.
    # Targeted Ahwak handling: this series source lists 30 episodes while TMDB
    # currently reports only 2. Keep source episode numbering in season 1.
    # This exception is limited to TMDB 261379 and the exact Ahwak series page.
    from urllib.parse import urlparse
    parsed_series_url = urlparse(series_url)
    is_ahwak_261379 = (
        str(tmdb_id) == "261379"
        and parsed_series_url.hostname in {"ahwaktv.net", "www.ahwaktv.net"}
        and parsed_series_url.path.rstrip("/") == "/view-serie.php"
        and parsed_series_url.query == "id=813"
    )
    new_items = []
    mapped_items = []
    for source_ep in scraped:
        global_number = int(source_ep["episode_number"])
        if is_ahwak_261379:
            target_season = 1
            local_number = global_number
        else:
            if global_number > total_tmdb_episodes:
                raise SystemExit(
                    f"توقف آمن: المصدر يعرض الحلقة الإجمالية {global_number}، "
                    f"بينما خريطة TMDB الحالية تضم {total_tmdb_episodes} حلقة فقط. "
                    "لم يتم إنشاء معاينة قابلة للاعتماد."
                )
            source_season = source_ep.get("season_number")
            target_season = None
            local_number = None
            if source_season is not None:
                hinted_season = int(source_season)
                if hinted_season in season_map and global_number <= season_map[hinted_season]:
                    target_season = hinted_season
                    local_number = global_number
            if target_season is None:
                offset = 0
                for season_number, episode_count in season_map.items():
                    if global_number <= offset + episode_count:
                        target_season = season_number
                        local_number = global_number - offset
                        break
                    offset += episode_count
            if target_season is None or local_number is None:
                raise SystemExit("تعذر إسناد حلقة إلى موسم موثوق؛ أوقفنا العملية.")
        mapped = {
            "season_number": target_season,
            "episode_number": local_number,
            "title": f"{item.get('title', 'مسلسل')} - الموسم {target_season} - الحلقة {local_number}",
            "duration": source_ep.get("duration", "42:00"),
            "page_url": source_ep["page_url"],
            "source_episode_number": global_number,
        }
        is_existing = (
            local_number in existing_numbers[target_season] or mapped["page_url"] in existing_urls
        )
        mapped["is_existing"] = is_existing
        mapped_items.append(mapped)
        if not is_existing:
            new_items.append(mapped)
            existing_numbers[target_season].add(local_number)
            existing_urls.add(mapped["page_url"])

    if not mapped_items:
        raise SystemExit("لم يتم العثور على حلقات قابلة للتوزيع على المواسم.")

    season_reports = []
    for season_number, episode_count in season_map.items():
        found = [ep for ep in mapped_items if ep["season_number"] == season_number]
        added = [ep for ep in new_items if ep["season_number"] == season_number]
        season_reports.append({
            "season_number": season_number,
            "tmdb_episode_count": episode_count,
            "found_episode_count": len(found),
            "existing_episode_count": len(found) - len(added),
            "new_episode_count": len(added),
            "new_episode_numbers": [ep["episode_number"] for ep in added],
        })

    report = {
        "tmdb_id": tmdb_id,
        "title": item.get("title", ""),
        "is_new_series": is_new_series,
        "season_map": {str(k): v for k, v in season_map.items()},
        "season_reports": season_reports,
        "season_number": None,
        "source_url": series_url,
        "existing_episode_count": sum(r["existing_episode_count"] for r in season_reports),
        "found_episode_count": len(mapped_items),
        "new_episode_count": len(new_items),
        "new_episode_numbers": [
            f"S{ep['season_number']:02d}E{ep['episode_number']:02d}" for ep in new_items
        ],
        "found_episodes": mapped_items,
        "new_episodes": new_items,
        "write_changes": not dry_run,
    }
    PREVIEW_FILE.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if dry_run:
        print("[معاينة فقط] لم يتم تعديل channels/series_list.json.")
        return
    if not new_items and not is_new_series:
        print("[لا تغيير] لا توجد حلقات جديدة للحفظ.")
        return

    for episode in new_items:
        target = by_season[episode["season_number"]]
        clean_episode = {k: v for k, v in episode.items()
                         if k not in ("season_number", "source_episode_number", "is_existing")}
        target.setdefault("episodes", []).append(clean_episode)
    for season in seasons:
        season.setdefault("episodes", []).sort(
            key=lambda ep: int(ep.get("episode_number", 0))
        )
    seasons.sort(key=lambda season: int(season.get("season_number", 0)))
    if is_new_series:
        data.append(item)
    safe_save(DATA_FILE, data, original_count)
    print(
        f"[تم الحفظ] {'أُضيف المسلسل' if is_new_series else 'حُدّث المسلسل'} "
        f"TMDB {tmdb_id} مع {len(new_items)} حلقة جديدة موزعة على المواسم."
    )


if __name__ == "__main__":
    main()
