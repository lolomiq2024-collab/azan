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
    from tools.http_extractor import extract_http, HTTPRateLimitError
except ImportError:
    try:
        from http_extractor import extract_http, HTTPRateLimitError
    except ImportError:
        extract_http = None
        HTTPRateLimitError = RuntimeError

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


def pick_best_nonduplicate_stream(
    videos: list[dict],
    task: dict,
    entries: dict[str, dict],
    task_by_key: dict[str, dict],
    active_keys: set[str],
    updated_keys: set[str],
) -> dict | None:
    """يفضّل أفضل سيرفر غير مستخدم لحلقة أخرى؛ لا يسقط إلى التكرار إلا إذا لم يوجد بديل."""
    distinct = [
        video for video in videos
        if not duplicate_stream_owner(
            task, video.get("url", ""), entries, task_by_key, active_keys, updated_keys
        )
    ]
    return pick_best_stream(distinct or videos)


def hls_duration_seconds(url: str, referer: str = "", depth: int = 0) -> float | None:
    """يقرأ مدة m3u8، ويتبع أول variant عند كونها قائمة master."""
    if not url or ".m3u8" not in url.lower() or depth > 1:
        return None
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            text = resp.read(2_000_000).decode("utf-8", errors="replace")
        durations = []
        for line in text.splitlines():
            if line.startswith("#EXTINF:"):
                try:
                    durations.append(float(line.split(":", 1)[1].split(",", 1)[0]))
                except ValueError:
                    pass
        if durations:
            return sum(durations)
        variants = []
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
                candidate = lines[i + 1].strip()
                if candidate and not candidate.startswith("#"):
                    from urllib.parse import urljoin
                    variants.append(urljoin(url, candidate))
        if variants:
            return hls_duration_seconds(variants[0], url, depth + 1)
    except Exception:
        return None
    return None


def wait_for_media(page, found: dict, max_seconds: float = POST_PLAY_WAIT_SECONDS) -> None:
    waited = 0.0
    while not found and waited < max_seconds:
        page.wait_for_timeout(500)
        waited += 0.5
    if found:
        page.wait_for_timeout(800)


class BrowserRateLimitError(RuntimeError):
    """Raised when any browser navigation receives HTTP 429."""


def extract_with_shared_browser(
    context,
    page_url: str,
    wait_seconds: int = 5,
    max_embeds: int = 8,
    nav_timeout_ms: int = 12000,
) -> list[dict]:
    found: dict[str, dict] = {}
    rate_limited = {"value": False, "url": ""}

    def check_rate_limit():
        if rate_limited["value"]:
            raise BrowserRateLimitError(f"HTTP 429 rate limit from {rate_limited['url']}")

    def add(url: str, referer: str, source: str, fmt: str | None = None):
        url = normalize_media_url(url)
        if url and url not in found:
            found[url] = {"url": url, "format": fmt or detect_format(url),
                          "referer": referer, "source": source}

    current = {"referer": page_url, "source": "page"}

    def handle_response(response):
        try:
            if response.status == 429:
                rate_limited["value"] = True
                rate_limited["url"] = response.url
                return
            req_url = response.url
            referer = response.request.headers.get("referer", current["referer"])
            if VIDEO_PATTERN.search(req_url):
                add(req_url, referer, current["source"])
            else:
                ctype = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
                fmt = MEDIA_CTYPES.get(ctype)
                if fmt:
                    add(req_url, referer, current["source"], fmt)
        except Exception:
            pass

    def handle_request(request):
        try:
            if VIDEO_PATTERN.search(request.url):
                add(request.url, request.headers.get("referer", current["referer"]), current["source"])
        except Exception:
            pass

    # Observe responses before URL resolution because the resolver navigates too.
    context.on("response", handle_response)
    context.on("request", handle_request)
    try:
        try:
            resolved_url = resolve_watch_url_in_context(
                context, page_url, wait_seconds=min(wait_seconds, 3)
            )
        except Exception:
            check_rate_limit()
            resolved_url = normalize_ar_url(page_url)
        check_rate_limit()

        current["referer"] = resolved_url
        page = context.new_page()
        page.set_default_timeout(nav_timeout_ms)
        embeds = []
        try:
            page.goto(resolved_url, wait_until="domcontentloaded", timeout=nav_timeout_ms)
            check_rate_limit()
            page.wait_for_timeout(wait_seconds * 1000)
            check_rate_limit()
            try_play(page, rounds=1)
            check_rate_limit()
            wait_for_media(page, found)
            check_rate_limit()
            for fr in page.frames:
                for u in scan_resources(fr):
                    add(u, fr.url or resolved_url, "resource-timing")
            check_rate_limit()

            for frame in page.frames:
                try:
                    html = clean(frame.content())
                except Exception:
                    check_rate_limit()
                    continue
                for m in VIDEO_PATTERN.findall(html):
                    add(m, frame.url or resolved_url,
                        "page" if frame == page.main_frame else "iframe")
                if frame != page.main_frame and frame.url.startswith("http"):
                    embeds.append(frame.url)
            try:
                for src in page.eval_on_selector_all(
                    "iframe[src]", "els => els.map(e => e.getAttribute('src'))"
                ):
                    if src and src.startswith("http"):
                        embeds.append(clean(src))
            except Exception:
                check_rate_limit()
        except BrowserRateLimitError:
            raise
        except Exception as exc:
            check_rate_limit()
            print(f"  [!] تعذر إكمال الصفحة {resolved_url}: {str(exc)[:100]}", flush=True)
        finally:
            try:
                page.close()
            except Exception:
                pass

        check_rate_limit()
        embeds = list(dict.fromkeys(embeds))[:max_embeds]
        for embed_url in embeds:
            check_rate_limit()
            current["referer"] = embed_url
            current["source"] = embed_url
            sub = context.new_page()
            sub.set_default_timeout(nav_timeout_ms)
            try:
                sub.set_extra_http_headers({"Referer": resolved_url})
                sub.goto(embed_url, wait_until="domcontentloaded", timeout=nav_timeout_ms)
                check_rate_limit()
                sub.wait_for_timeout(min(wait_seconds, 3) * 1000)
                check_rate_limit()
                try_play(sub, rounds=1)
                check_rate_limit()
                wait_for_media(sub, found, 6)
                check_rate_limit()
                for fr in sub.frames:
                    for u in scan_resources(fr):
                        add(u, embed_url, embed_url)
                for frame in sub.frames:
                    try:
                        html = clean(frame.content())
                    except Exception:
                        check_rate_limit()
                        continue
                    for m in VIDEO_PATTERN.findall(html):
                        add(m, embed_url, embed_url)
            except BrowserRateLimitError:
                raise
            except Exception:
                check_rate_limit()
            finally:
                try:
                    sub.close()
                except Exception:
                    pass

        check_rate_limit()
        return list(found.values())
    finally:
        try:
            context.remove_listener("response", handle_response)
            context.remove_listener("request", handle_request)
        except Exception:
            pass


def load_json_file(path: str, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            return json.loads(content) if content else default
    except Exception as exc:
        print(f"[!] تعذر قراءة {path}: {exc}", flush=True)
        return default


def save_output_file(output_path: str, results: dict[str, dict]):
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "updated_at": now_iso,
        "total": len(results),
        "items": results,
    }
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def parse_ids(value) -> set[str]:
    """يحوّل "1,2; 3" إلى {"1","2","3"}."""
    return {x.strip() for x in str(value or "").replace(";", ",").split(",") if x.strip()}


def filter_tasks_by_keys(tasks: list[dict], requested_keys: set[str]) -> list[dict]:
    """يُبقي المهام ذات المفاتيح المطلوبة ويحافظ على ترتيب القائمة الأصلية."""
    return [task for task in tasks if task.get("key") in requested_keys]


def git_publish(path: str, message: str, retries: int = 3) -> bool:
    """
    يدفع ملفاً واحداً إلى الفرع الحالي أثناء التشغيل (دفع دوري).
    يعيد المحاولة مع pull --rebase، ولا يلمس غير هذا الملف.
    """
    branch = os.environ.get("TARGET_BRANCH") or os.environ.get("GITHUB_REF_NAME") or "main"

    def run(*args):
        return subprocess.run(args, capture_output=True, text=True)

    run("git", "add", path)
    if run("git", "diff", "--staged", "--quiet").returncode == 0:
        return True  # لا تغييرات
    commit = run("git", "commit", "-m", message)
    if commit.returncode != 0:
        print(f"    [git] فشل commit: {commit.stderr.strip()[:120]}", flush=True)
        return False
    for attempt in range(1, retries + 1):
        pull = run("git", "pull", "--rebase", "origin", branch)
        if pull.returncode != 0:
            run("git", "rebase", "--abort")
            print(f"    [git] فشل rebase (محاولة {attempt}): {pull.stderr.strip()[:120]}", flush=True)
        else:
            push = run("git", "push", "origin", f"HEAD:{branch}")
            if push.returncode == 0:
                print(f"    [git] تم دفع {path}", flush=True)
                if branch == "final":
                    subprocess.run(["python3", "tools/mirror_data.py"], check=False)
                return True
            print(f"    [git] فشل push (محاولة {attempt}): {push.stderr.strip()[:120]}", flush=True)
        time.sleep(3 * attempt)
    return False


def build_tasks(movies_data: list, series_data: list, target_tmdb: str = "", exclude_tmdb: str = "") -> list[dict]:
    tasks = []
    include = parse_ids(target_tmdb)
    exclude = parse_ids(exclude_tmdb)

    for m in movies_data or []:
        tmdb = str(m.get("tmdb", "")).strip()
        if not tmdb or (include and tmdb not in include) or tmdb in exclude:
            continue
        page_url = (m.get("url") or m.get("page_url") or "").strip()
        if not page_url:
            continue
        tasks.append(
            {
                "key": f"movie_{tmdb}",
                "type": "movie",
                "tmdb": int(tmdb) if tmdb.isdigit() else tmdb,
                "title": m.get("title", ""),
                "page_url": page_url,
            }
        )

    for s in series_data or []:
        tmdb = str(s.get("tmdb", "")).strip()
        if not tmdb or (include and tmdb not in include) or tmdb in exclude:
            continue
        series_title = s.get("title", "")
        for season in s.get("seasons") or []:
            s_num = season.get("season_number", 1)
            for ep in season.get("episodes") or []:
                e_num = ep.get("episode_number")
                page_url = (ep.get("page_url") or ep.get("url") or "").strip()
                if e_num is None or not page_url:
                    continue
                tasks.append(
                    {
                        "key": f"tv_{tmdb}_s{s_num}_e{e_num}",
                        "type": "tv",
                        "tmdb": int(tmdb) if tmdb.isdigit() else tmdb,
                        "series_id": str(s.get("series_id", "")),
                        "series_title": series_title,
                        "season": s_num,
                        "episode": e_num,
                        "title": ep.get("title", f"{series_title} S{s_num}E{e_num}"),
                        "page_url": page_url,
                    }
                )

    return tasks


def main():
    parser = argparse.ArgumentParser(description="استخراج دفعي للروابط المباشرة")
    parser.add_argument("--input", default="channels/extract_list.json")
    parser.add_argument("--series-input", default="channels/series_list.json")
    parser.add_argument("--output", default="channels/links.json")
    parser.add_argument("--wait", type=int, default=5)
    parser.add_argument("--page-timeout", type=int, default=12, help="مهلة فتح الصفحة بالثواني")
    parser.add_argument("--limit", type=int, default=0, help="الحد الأقصى لعدد الصفحات المستخرجة بالمتصفح في هذه الدفعة (0 = بلا حد)")
    parser.add_argument("--max-minutes", type=float, default=150.0, help="إيقاف الدفعة بأمان قبل بلوغ الحد الزمني للـ job")
    parser.add_argument(
        "--skip-alive-check",
        action="store_true",
        help="تخطي الفحص الشبكي للروابط الدائمة فقط. فحص انتهاء الصلاحية للروابط المؤقتة يعمل دائماً.",
    )
    parser.add_argument(
        "--safety-minutes",
        type=float,
        default=300.0,
        help="يُعاد استخراج الرابط المؤقت إذا بقي على انتهائه أقل من هذه المدة. "
        "يجب أن تزيد عن الفاصل بين تشغيلين مجدولين (4 ساعات) مع هامش للتأخير.",
    )
    parser.add_argument(
        "--default-ttl-hours",
        type=float,
        default=12.0,
        help="مدة صلاحية افتراضية للروابط المؤقتة التي لا تحمل وقت انتهاء صريحاً",
    )
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-http", action="store_true", help="تعطيل الاستخراج الأولي بـ HTTP فقط واستخدام المتصفح مباشرة")
    parser.add_argument("--http-timeout", type=int, default=15, help="مهلة طلبات HTTP بالثواني")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--adaptive-safety", action="store_true", help="اختيار هامش التجديد من مدة كل رابط")
    parser.add_argument("--tmdb", default="", help="رقم TMDB واحد أو عدة أرقام مفصولة بفواصل")
    parser.add_argument("--exclude-tmdb", default="", help="أرقام TMDB تُستثنى من هذا التشغيل (مفصولة بفواصل)")
    parser.add_argument(
        "--keys-file",
        default="",
        help="ملف JSON يحوي مفاتيح مهام محددة لاستخراجها فقط (مثال tv_123_s1_e4)",
    )
    parser.add_argument(
        "--push-every",
        type=int,
        default=0,
        help="ادفع ملف الإخراج إلى git كل N عنصر أثناء التشغيل (0 = لا دفع دوري)",
    )
    args = parser.parse_args()

    start_monotonic = time.monotonic()
    max_seconds = args.max_minutes * 60.0 if args.max_minutes and args.max_minutes > 0 else None
    safety_seconds = max(args.safety_minutes, 0) * 60.0
    default_ttl = max(args.default_ttl_hours, 0.1) * 3600.0

    movies_data = load_json_file(args.input, [])
    series_data = load_json_file(args.series_input, [])
    existing_raw = load_json_file(args.output, {})

    existing_items: dict[str, dict] = {}
    if isinstance(existing_raw, dict):
        if isinstance(existing_raw.get("items"), dict):
            existing_items = existing_raw["items"]
        else:
            existing_items = {
                k: v for k, v in existing_raw.items() if isinstance(v, dict) and "direct_url" in v
            }

    tasks = build_tasks(movies_data, series_data, target_tmdb=args.tmdb, exclude_tmdb=args.exclude_tmdb)
    if args.keys_file:
        requested_keys = load_json_file(args.keys_file, [])
        if not isinstance(requested_keys, list):
            raise ValueError(f"يجب أن يحتوي {args.keys_file} على مصفوفة JSON من مفاتيح المهام.")
        requested_keys = {str(key) for key in requested_keys}
        tasks = filter_tasks_by_keys(tasks, requested_keys)
        print(f"تم تقييد الدفعة إلى {len(tasks)} مفتاح حلقة مكتشف.", flush=True)
    print(f"إجمالي العناصر المطلوب معالجتها: {len(tasks)}", flush=True)

    results: dict[str, dict] = dict(existing_items)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_ts = time.time()

    # كل عنصر معلّق يحمل أولوية: الأصغر يُعالج أولاً
    #   (0, 0)      : عنصر جديد بلا رابط، أو --force
    #   (1, expiry) : رابط مؤقت منتهٍ أو قارب على الانتهاء (الأقدم انتهاءً أولاً)
    #   (2, 0)      : رابط دائم فشل فحصه الشبكي
    pending: list[tuple[tuple[int, float], dict]] = []
    existing_duplicate_keys = duplicate_stream_keys(tasks, existing_items)
    task_by_key = {task["key"]: task for task in tasks}
    stats = {"fresh": 0, "expired": 0, "missing": 0, "permanent_ok": 0, "permanent_dead": 0, "duplicates": 0}

    for task in tasks:
        key = task["key"]
        page_url = normalize_ar_url(task["page_url"])

        if is_direct_media_url(page_url):
            results[key] = {
                **task,
                "direct_url": page_url,
                "format": detect_format(page_url),
                "referer": page_url,
                "updated_at": now_iso,
            }
            continue

        old_entry = existing_items.get(key)

        if key in existing_duplicate_keys:
            stats["duplicates"] += 1
            print(f"[!] رابط محفوظ مكرر للحلقة {key}؛ ستتم إعادة استخراجه والتحقق منه.", flush=True)
            pending.append(((0, 0.0), task))
            continue

        if args.force:
            pending.append(((0, 0.0), task))
            continue

        if not old_entry or not old_entry.get("direct_url"):
            stats["missing"] += 1
            pending.append(((0, 0.0), task))
            continue

        expiry = link_expiry_ts(old_entry, default_ttl)
        if expiry is not None:
            margin = adaptive_safety_seconds(old_entry, safety_seconds) if args.adaptive_safety else safety_seconds
            if now_ts >= expiry - margin:
                stats["expired"] += 1
                pending.append(((1, float(expiry)), task))
            else:
                stats["fresh"] += 1
                results[key] = old_entry
            continue

        # رابط دائم: لا يوجد وقت انتهاء، نكتفي بالفحص الشبكي (إلا مع --skip-alive-check)
        if args.skip_alive_check or is_link_alive(
            old_entry["direct_url"], referer=old_entry.get("referer", "")
        ):
            stats["permanent_ok"] += 1
            results[key] = old_entry
        else:
            stats["permanent_dead"] += 1
            pending.append(((2, 0.0), task))

    pending.sort(key=lambda p: p[0])
    pending_browser_tasks = [t for _, t in pending]

    print(
        "الحالة: "
        f"سليم={stats['fresh']} | منتهٍ/يقارب الانتهاء={stats['expired']} | "
        f"بلا رابط={stats['missing']} | دائم سليم={stats['permanent_ok']} | "
        f"دائم ميت={stats['permanent_dead']} | مكرر={stats['duplicates']}",
        flush=True,
    )
    print(f"عدد الصفحات المطلوب تحديثها: {len(pending_browser_tasks)}", flush=True)
    if args.limit and args.limit > 0:
        pending_browser_tasks = pending_browser_tasks[: args.limit]
        print(f"سيتم تنفيذ هذه الدفعة حتى {len(pending_browser_tasks)} صفحة كحد أقصى.", flush=True)
    active_keys = {task["key"] for task in pending_browser_tasks}
    updated_keys: set[str] = set()

    # المرحلة الأولى: استخراج سريع بـ HTTP فقط بدون تشغيل Chromium
    if pending_browser_tasks and not args.no_http and extract_http is not None:
        http_ok = 0
        fallback_tasks: list[dict] = []
        rate_limited = False
        total_http = len(pending_browser_tasks)
        print(f"بدء الاستخراج السريع عبر HTTP فقط ({total_http} صفحة)...", flush=True)
        for idx, task in enumerate(pending_browser_tasks, start=1):
            if max_seconds and (time.monotonic() - start_monotonic) >= max_seconds:
                print(
                    f"\n[!] تم بلوغ الحد الزمني الآمن ({args.max_minutes} دقيقة)؛ سيتم حفظ التقدم الحالي والخروج بأمان.",
                    flush=True,
                )
                fallback_tasks = []
                break
            key = task["key"]
            try:
                videos = extract_http(task["page_url"], timeout=max(args.http_timeout, 5))
            except HTTPRateLimitError as exc:
                rate_limited = True
                print(f"    [!] تم إيقاف الدفعة فوراً بسبب HTTP 429: {str(exc)[:160]}", flush=True)
                break
            except Exception as exc:
                print(f"    [!] خطأ HTTP لـ {key}: {str(exc)[:100]}", flush=True)
                videos = []
            best = pick_best_nonduplicate_stream(
                videos, task, results, task_by_key, active_keys, updated_keys
            )
            if best:
                duplicate_of = duplicate_stream_owner(
                    task, best["url"], results, task_by_key, active_keys, updated_keys
                )
                if duplicate_of:
                    print(
                        f"[!] HTTP أعاد مسار الحلقة {duplicate_of} للحلقة {key}؛ "
                        "سيُجرّب المتصفح قبل اعتماد الرابط.",
                        flush=True,
                    )
                    fallback_tasks.append(task)
                    continue
                http_ok += 1
                print(f"[HTTP {idx}/{total_http}] [+] {key} ({best['format']}): {best['url'][:80]}...", flush=True)
                results[key] = {
                    **task,
                    "direct_url": best["url"],
                    "format": best["format"],
                    "referer": best.get("referer", task["page_url"]),
                    "extractor": "http",
                    "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                updated_keys.add(key)
                if http_ok % 10 == 0:
                    save_output_file(args.output, results)
                if args.push_every and http_ok % args.push_every == 0:
                    save_output_file(args.output, results)
                    git_publish(args.output, f"Update {os.path.basename(args.output)} HTTP ({http_ok}/{total_http})")
            else:
                print(f"[HTTP {idx}/{total_http}] [-] {key} -> سيتحول إلى المتصفح الاحتياطي", flush=True)
                fallback_tasks.append(task)
        save_output_file(args.output, results)
        print(
            f"نتيجة HTTP فقط: نجح={http_ok} | يحتاج متصفح احتياطي={len(fallback_tasks)}",
            flush=True,
        )
        pending_browser_tasks = [] if rate_limited else fallback_tasks

    # المرحلة الثانية (اختيارية/احتياطية): تشغيل Chromium فقط للعناصر التي فشل HTTP فيها
    if pending_browser_tasks and not args.no_browser:
        nav_ms = max(args.page_timeout, 5) * 1000
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = launch_browser(p, headless=True)
            context = make_context(browser)
            context.set_default_timeout(nav_ms)

            for idx, task in enumerate(pending_browser_tasks, start=1):
                if max_seconds and (time.monotonic() - start_monotonic) >= max_seconds:
                    print(
                        f"\n[!] تم بلوغ الحد الزمني الآمن ({args.max_minutes} دقيقة)؛ سيتم حفظ التقدم الحالي والخروج بأمان.",
                        flush=True,
                    )
                    break

                key = task["key"]
                print(f"[{idx}/{len(pending_browser_tasks)}] استخراج (متصفح): {key} -> {task['title']}", flush=True)
                try:
                    videos = extract_with_shared_browser(
                        context,
                        task["page_url"],
                        wait_seconds=args.wait,
                        nav_timeout_ms=nav_ms,
                    )
                except BrowserRateLimitError as exc:
                    print(f"    [!] إيقاف الدفعة فوراً بسبب HTTP 429 في المتصفح: {str(exc)[:160]}", flush=True)
                    break
                best = pick_best_nonduplicate_stream(
                    videos, task, results, task_by_key, active_keys, updated_keys
                )
                if best:
                    duplicate_of = duplicate_stream_owner(
                        task, best["url"], results, task_by_key, active_keys, updated_keys
                    )
                    if duplicate_of:
                        print(
                            f"    [!] المصدر أعاد مسار الحلقة {duplicate_of} أيضًا؛ "
                            f"لن يُسجّل كحلقة مستقلة: {key}.",
                            flush=True,
                        )
                        old_entry = existing_items.get(key)
                        if old_entry and stream_identity(old_entry.get("direct_url", "")) != stream_identity(best["url"]):
                            results[key] = old_entry
                        else:
                            results[key] = {
                                **task,
                                "duplicate_of": duplicate_of,
                                "extractor": "duplicate_guard",
                                "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            }
                    else:
                        print(f"    [+] تم التقاط ({best['format']}): {best['url'][:80]}...", flush=True)
                        results[key] = {
                            **task,
                            "direct_url": best["url"],
                            "format": best["format"],
                            "referer": best.get("referer", task["page_url"]),
                            "extractor": "browser",
                            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        }
                        updated_keys.add(key)
                else:
                    print(f"    [-] لم يتم العثور على رابط لـ: {key}", flush=True)
                    if key in existing_items:
                        results[key] = existing_items[key]

                if idx % 3 == 0 or idx == len(pending_browser_tasks):
                    save_output_file(args.output, results)
                if args.push_every and idx % args.push_every == 0:
                    save_output_file(args.output, results)
                    git_publish(args.output, f"Update {os.path.basename(args.output)} ({idx}/{len(pending_browser_tasks)})")

            browser.close()

    save_output_file(args.output, results)
    print(f"\nتم حفظ {len(results)} رابطاً في: {args.output}", flush=True)


if __name__ == "__main__":
    main()
