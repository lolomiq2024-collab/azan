import argparse
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import parse_qs, parse_qsl, unquote, urlparse

from playwright.sync_api import sync_playwright

try:
    from tools.extractor import (
        SUPPORTED_EXTENSIONS,
        USER_AGENT,
        VIDEO_PATTERN,
        clean,
        detect_format,
        launch_browser,
        normalize_ar_url,
        resolve_watch_url_in_context,
        try_play,
    )
except ImportError:
    from extractor import (
        SUPPORTED_EXTENSIONS,
        USER_AGENT,
        VIDEO_PATTERN,
        clean,
        detect_format,
        launch_browser,
        normalize_ar_url,
        resolve_watch_url_in_context,
        try_play,
    )

try:
    from tools.http_extractor import extract_http
except ImportError:
    try:
        from http_extractor import extract_http
    except ImportError:
        extract_http = None

STEALTH_JS = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"


def make_context(browser):
    ctx = browser.new_context(user_agent=USER_AGENT, service_workers="block")
    ctx.add_init_script(STEALTH_JS)
    return ctx


def scan_resources(frame) -> list[str]:
    try:
        urls = frame.evaluate(
            """() => {
              const out = performance.getEntriesByType('resource').map(e => e.name);
              document.querySelectorAll('video, video source, audio, source').forEach(v => {
                if (v.currentSrc) out.push(v.currentSrc);
                if (v.src) out.push(v.src);
              });
              return out;
            }"""
        )
    except Exception:
        return []
    return [u for u in urls if isinstance(u, str) and VIDEO_PATTERN.search(u)]


POST_PLAY_WAIT_SECONDS = 10

MEDIA_CTYPES = {
    "application/vnd.apple.mpegurl": "m3u8",
    "application/x-mpegurl": "m3u8",
    "audio/mpegurl": "m3u8",
    "application/dash+xml": "mpd",
    "video/mp4": "mp4",
    "video/webm": "webm",
}

DIRECT_EXT_RE = re.compile(
    rf"\.(?:{'|'.join(SUPPORTED_EXTENSIONS)})(?:[?#&]|$)",
    re.IGNORECASE,
)


def is_direct_media_url(url: str) -> bool:
    return bool(url and DIRECT_EXT_RE.search(url.strip()))


def normalize_media_url(url: str) -> str:
    """استبدال روابط JWPlayer التتبعية بالرابط الإعلامي المضمّن في mu."""
    url = clean(url)
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.path.lower().endswith(("/ping.gif", "/ping.png")):
        embedded = parse_qs(parsed.query).get("mu", [""])[0]
        return clean(unquote(embedded)) if embedded else ""
    return url


def stream_identity(url: str) -> str:
    """هوية للبث تحتفظ بمعرّفات الفيديو وتتجاهل معاملات التوقيع المؤقتة المعروفة."""
    parsed = urlparse(normalize_media_url(url))
    if parsed.scheme not in ("http", "https"):
        return ""
    if not parsed.hostname:
        return ""
    transient = {
        "signature", "sig", "expires", "expire", "policy", "key-pair-id", "auth_key",
        "hdnts", "hdnea", "t", "s", "e",
    }
    stable_query = sorted(
        (key.lower(), value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in transient
        and not key.lower().startswith(("x-amz-", "x-goog-", "x-ms-"))
    )
    query_part = "&".join(f"{key}={value}" for key, value in stable_query)
    host = parsed.hostname.lower()
    if parsed.port and not (parsed.scheme.lower() == "https" and parsed.port == 443) and not (parsed.scheme.lower() == "http" and parsed.port == 80):
        host = f"{host}:{parsed.port}"
    path = unquote(parsed.path).rstrip("/")
    return f"{host}{path}?{query_part}"


def episode_source_scope(task: dict):
    """نطاق المقارنة: المسلسل والموسم ومضيف صفحات الحلقات."""
    if task.get("type") != "tv" or not task.get("series_id"):
        return None
    source_host = (urlparse(task.get("page_url", "")).hostname or "").lower()
    if not source_host:
        return None
    if "laroza" in source_host:
        source_host = "laroza"
    return str(task["series_id"]), str(task.get("season", "")), source_host


def duplicate_stream_keys(tasks: list[dict], entries: dict[str, dict]) -> set[str]:
    """يعيد مفاتيح الحلقات التي تشترك مع حلقة أخرى في مسار بث ثابت."""
    task_by_key = {task.get("key"): task for task in tasks}
    groups: dict[tuple, list[str]] = {}
    for key, entry in entries.items():
        task = task_by_key.get(key, entry)
        scope = episode_source_scope(task)
        identity = stream_identity(entry.get("direct_url", ""))
        if not scope or not identity:
            continue
        groups.setdefault((*scope, identity), []).append(key)
    return {key for keys in groups.values() if len(keys) > 1 for key in keys}


def duplicate_stream_owner(
    task: dict,
    media_url: str,
    entries: dict[str, dict],
    task_by_key: dict[str, dict] | None = None,
    active_keys: set[str] | None = None,
    updated_keys: set[str] | None = None,
) -> str | None:
    """يكشف إن كان الرابط مستخدماً لحلقة أخرى ضمن المصدر والموسم نفسيهما."""
    identity = stream_identity(media_url)
    scope = episode_source_scope(task)
    if not identity or not scope:
        return None
    task_by_key = task_by_key or {}
    active_keys = active_keys or set()
    updated_keys = updated_keys or set()
    for other_key, entry in entries.items():
        if other_key == task.get("key"):
            continue
        if other_key in active_keys and other_key not in updated_keys:
            continue  # لا تقارن بنتيجة قديمة لحلقة ستعاد معالجتها في هذه الدفعة
        other_task = task_by_key.get(other_key, entry)
        if episode_source_scope(other_task) != scope:
            continue
        if stream_identity(entry.get("direct_url", "")) == identity:
            return other_key
    return None


def is_link_alive(url: str, referer: str = "", timeout: int = 5) -> bool:
    if not url or not url.startswith("http"):
        return False
    headers = {"User-Agent": USER_AGENT, "Range": "bytes=0-1023"}
    if referer:
        headers["Referer"] = referer

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = getattr(resp, "status", 200)
                if code in (200, 206):
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype:
                        return False
                    return True
        except urllib.error.HTTPError as e:
            if e.code == 405 and method == "HEAD":
                continue
            return False
        except Exception:
            if method == "HEAD":
                continue
            return False
    return False


# ---------------------------------------------------------------------------
# كشف انتهاء صلاحية الروابط المؤقتة
# ---------------------------------------------------------------------------

EPOCH_MIN = 1_000_000_000  # أي رقم أكبر من هذا نعتبره وقتاً (epoch بالثواني)
# باراميترات تدل على أن الرابط مؤقت حتى لو لم نعرف وقت انتهائه بدقة
TEMP_KEYS = ("tkn", "token", "sig", "signature", "hdnts", "wmsauthsign")


def _parse_iso(ts: str):
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None


def link_expiry_ts(entry: dict, default_ttl: float):
    """
    وقت انتهاء الرابط (epoch بالثواني)، أو None إن كان الرابط دائماً.
    الترتيب:
      1) s + e   : s = وقت التوقيع، e = المدة بالثواني (مثل trkarb...artrk.online)
      2) expires / exp / e : وقت انتهاء مطلق
      3) X-Amz-Date + X-Amz-Expires
      4) tms : وقت انتهاء مطلق (روابط foupix)
      5) وجود tkn / token / sig ... بدون وقت صريح: updated_at + المدة الافتراضية
    """
    url = entry.get("direct_url") or ""
    q = {k.lower(): v[0] for k, v in parse_qs(urlparse(url).query).items() if v}

    def as_num(key):
        try:
            return int(float(q[key]))
        except (KeyError, ValueError):
            return None

    s, e = as_num("s"), as_num("e")
    if s and e and s > EPOCH_MIN:
        return s + e if e < EPOCH_MIN else e

    for key in ("expires", "expire", "exp", "expiry", "e"):
        v = as_num(key)
        if v and v > EPOCH_MIN:
            return v // 1000 if v > 100_000_000_000 else v

    if "x-amz-date" in q and "x-amz-expires" in q:
        try:
            signed = datetime.strptime(q["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return signed.timestamp() + int(q["x-amz-expires"])
        except Exception:
            pass

    # روابط foupix: tms = وقت الانتهاء المطلق (tms - v = 21600 ثانية = 6 ساعات)
    tms = as_num("tms")
    if tms and tms > EPOCH_MIN:
        return tms // 1000 if tms > 100_000_000_000 else tms

    parsed_url = urlparse(url)
    host = parsed_url.hostname or ""
    is_tracking = parsed_url.path.lower().endswith(("/ping.gif", "/ping.png"))
    if is_tracking or any(k in q for k in TEMP_KEYS) or host.endswith(("cdnz.quest", "dl365s.com")):
        base = _parse_iso(entry.get("updated_at", ""))
        return (base + default_ttl) if base else 0  # 0 = اعتبره منتهياً

    return None


def adaptive_safety_seconds(entry: dict, fallback: float) -> float:
    """هامش التجديد حسب مدة الرابط: الطويل يجدد مبكرًا، والقصير قبل انتهائه بنصف ساعة."""
    url = entry.get("direct_url", "")
    try:
        q = {k.lower(): v[0] for k, v in parse_qs(urlparse(url).query).items() if v}
        ttl = int(float(q.get("e", "0")))
        if ttl >= 8 * 3600:
            return 5 * 3600
        if ttl >= 4 * 3600:
            return 2 * 3600
        if ttl >= 90 * 60:
            return 30 * 60
        if ttl > 0:
            return 15 * 60
        ttl = int(float(q.get("x-amz-expires", "0")))
        if ttl >= 8 * 3600:
            return 5 * 3600
        if ttl >= 4 * 3600:
            return 2 * 3600
        if ttl >= 90 * 60:
            return 30 * 60
        if ttl > 0:
            return 15 * 60
    except (TypeError, ValueError):
        pass
    return fallback


def probe_stream_performance(video: dict, sample_bytes: int = 131072, timeout: int = 8) -> tuple[bool, float, bool]:
    """اختبار قصير للاستجابة وسرعة تسليم جزء من الفيديو، مع فحص دعم Range."""
    url = video.get("url", "")
    if not url.startswith(("http://", "https://")):
        return False, 0.0, False
    headers = {"User-Agent": USER_AGENT, "Range": f"bytes=0-{sample_bytes - 1}"}
    referer = video.get("referer", "")
    if referer:
        headers["Referer"] = referer
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if status not in (200, 206) or "text/html" in ctype:
                return False, 0.0, False
            range_ok = status == 206
            data = resp.read(sample_bytes)
        elapsed = max(time.monotonic() - started, 0.001)
        if not data:
            return False, 0.0, range_ok
        return True, len(data) / elapsed, range_ok
    except Exception:
        return False, 0.0, False


def pick_best_stream(videos: list[dict]) -> dict | None:
    if not videos:
        return None
    if len(videos) == 1:
        # حتى الرابط الوحيد يخضع لفحص استجابة خفيف قبل حفظه؛ لا نرفضه
        # إذا فشل الفحص بسبب حظر بيئة CI، حتى لا نفقد نتائج الاستخراج.
        probe_stream_performance(videos[0])
        return videos[0]

    # استبعاد الإعلانات/الروابط الميتة ثم تفضيل المصدر الذي يسلّم البيانات
    # أسرع ويدعم HTTP Range (مهم للاستكمال والتنقل داخل الفيديو).
    probed = []
    for v in videos:
        alive, bytes_per_second, range_ok = probe_stream_performance(v)
        if alive:
            probed.append((bytes_per_second, range_ok, v))
    if probed:
        range_supported = [item for item in probed if item[1]]
        pool = range_supported or probed
        return max(pool, key=lambda item: item[0])[2]

    # عند تعذر الفحص (مثلاً حجب CI أو روابط تحتاج جلسة) نعود إلى
    # الترتيب الأصلي بدل إيقاف الاستخراج.
    measured = []
    for v in videos:
        duration = hls_duration_seconds(v.get("url", ""), v.get("referer", ""))
        measured.append((duration, v))
    known = [(duration, v) for duration, v in measured if duration is not None]
    long_streams = [(duration, v) for duration, v in known if duration >= 600]
    if long_streams:
        return max(long_streams, key=lambda item: item[0])[1]
    if known:
        return max(known, key=lambda item: item[0])[1]

    for kw in ("master", "1080", "720"):
        for v in videos:
            if kw in v.get("url", "").lower():
                return v
    for ext in ("m3u8", "mp4"):
        for v in videos:
            if v.get("format") == ext:
                return v
    return videos[0]

