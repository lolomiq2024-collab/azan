#!/usr/bin/env python3
"""مستخرج روابط الفيديو المباشرة عبر طلبات HTTP فقط (بدون Chromium/Playwright).

يعمل كطبقة أولى سريعة داخل batch_extract.py مع بقاء المتصفح كخيار احتياطي فقط
عند تعذّر الاستخراج المباشر. يعتمد على المكتبة القياسية في Python فقط.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable

class HTTPRateLimitError(RuntimeError):
    """Raised immediately when a source responds with HTTP 429."""


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

SUPPORTED_EXTENSIONS = ("m3u8", "mp4", "mpd", "webm", "mkv", "mov", "m3u")
EXT_PART = "|".join(SUPPORTED_EXTENSIONS)

VIDEO_RE = re.compile(
    rf"""https?://[^\s"'<>\\]+?\.(?:{EXT_PART})(?![A-Za-z0-9])(?:\?[^\s"'<>\\]*)?""",
    re.IGNORECASE,
)
SOURCE_SRC_RE = re.compile(
    r"""<source[^>]+src=["']([^"']+)["']""",
    re.IGNORECASE,
)
MEDIA_HREF_RE = re.compile(
    rf"""<a[^>]+href=["']([^"']+\.(?:{EXT_PART})(?:\?[^"']*)?)["']""",
    re.IGNORECASE,
)
IFRAME_SRC_RE = re.compile(
    r"""<iframe[^>]+src=["']([^"']+)["']""",
    re.IGNORECASE,
)
META_REFRESH_RE = re.compile(
    r"""<meta[^>]+http-equiv=["']?refresh["']?[^>]+content=["']?\d+\s*;\s*url=([^"'>\s]+)""",
    re.IGNORECASE,
)
PACKER_RE = re.compile(
    r"""eval\(function\(p,a,c,k,e,[dr]\)\{.*?\}\('((?:\\'|[^'])*)',\s*(\d+),\s*(\d+),\s*'((?:\\'|[^'])*)'\.split\('\|'\)""",
    re.DOTALL,
)

BASE62_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

AD_HOST_FRAGMENTS = (
    "doubleclick",
    "googlesyndication",
    "googletagmanager",
    "google-analytics",
    "cloudflareinsights",
    "facebook.com",
    "twitter.com",
    "x.com",
    "adskeeper",
    "popads",
    "propellerads",
    "histats",
    "yandex",
)

# بعض خوادم dl365s.com ترجع سلسلة شهادة ناقصة (ssl_verify=20).
# نسمح بالتجاوز فقط عند فشل التحقق القياسي لهذه النطاقات.
INCOMPLETE_CERT_SUFFIXES = (".dl365s.com", "dl365s.com")


def clean_text(text: str) -> str:
    return (
        text.replace("\\/", "/")
        .replace("\\u002F", "/")
        .replace("\\u0026", "&")
        .replace("&amp;", "&")
    )


def normalize_url(url: str) -> str:
    """يرمّز المسارات العربية والمسافات مع إبقاء الرموز الصالحة في الرابط."""
    url = clean_text(url or "").strip().split("#")[0]
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    encoded_path = urllib.parse.quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")
    return parsed._replace(path=encoded_path).geturl()


def detect_format(url: str) -> str:
    lower = url.lower()
    for ext in SUPPORTED_EXTENSIONS:
        if re.search(rf"\.{re.escape(ext)}(?:[?#&]|$)", lower):
            return ext
    return "mp4"


def is_ad_or_junk_url(url: str) -> bool:
    low = url.lower()
    if any(frag in low for frag in AD_HOST_FRAGMENTS):
        return True
    parsed = urllib.parse.urlparse(url)
    path_low = parsed.path.lower()
    if path_low.endswith((".gif", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".css", ".js", ".ico")):
        return True
    return False


def _is_incomplete_cert_host(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == s.lstrip(".") or host.endswith(s) for s in INCOMPLETE_CERT_SUFFIXES)


def fetch_html(url: str, referer: str = "", timeout: int = 15, max_bytes: int = 2_000_000) -> tuple[int, str, str]:
    """يجلب صفحة HTML مع دعم gzip وتحويلات HTTP وترميز الروابط العربية."""
    norm = normalize_url(url)
    if not norm.startswith(("http://", "https://")):
        return 0, norm, ""

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip",
        "Cache-Control": "no-cache, no-store, max-age=0",
        "Pragma": "no-cache",
    }
    if referer:
        headers["Referer"] = normalize_url(referer)

    req = urllib.request.Request(norm, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, normalize_url(resp.geturl()), raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise HTTPRateLimitError(f"HTTP 429 rate limit from {normalize_url(exc.geturl() or norm)}") from exc
        raw = exc.read(200_000) if exc.fp else b""
        if exc.headers and (exc.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        return exc.code, normalize_url(exc.geturl() or norm), raw.decode("utf-8", errors="replace")
    except Exception:
        return 0, norm, ""


def follow_meta_refresh(url: str, referer: str = "", timeout: int = 15, max_hops: int = 3) -> tuple[int, str, str]:
    """يجلب الصفحة ويتابع تحويلات <meta http-equiv='refresh'> حتى max_hops."""
    cur_url = normalize_url(url)
    cur_ref = referer
    status, final_url, html = 0, cur_url, ""
    for _ in range(max_hops + 1):
        status, final_url, html = fetch_html(cur_url, referer=cur_ref, timeout=timeout)
        if not html:
            break
        # لا نتابع meta-refresh إلا إذا كانت الصفحة قصيرة (تحويل فعلي)
        if len(html) < 4096:
            m = META_REFRESH_RE.search(html)
            if m:
                target = urllib.parse.urljoin(final_url, clean_text(m.group(1)))
                if normalize_url(target) != final_url:
                    cur_ref = final_url
                    cur_url = target
                    continue
        break
    return status, final_url, html


def probe_stream_http(url: str, referer: str = "", timeout: int = 10) -> bool:
    """فحص خفيف لرابط البث مع معالجة شهادة dl365s.com الناقصة فقط."""
    norm = normalize_url(url)
    if not norm.startswith(("http://", "https://")):
        return False
    headers = {"User-Agent": USER_AGENT, "Range": "bytes=0-1023"}
    if referer:
        headers["Referer"] = normalize_url(referer)

    contexts = [None]
    if _is_incomplete_cert_host(norm):
        contexts.append(ssl._create_unverified_context())

    for ctx in contexts:
        req = urllib.request.Request(norm, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                code = getattr(resp, "status", 200)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if code in (200, 206) and "text/html" not in ctype:
                    return True
                return False
        except urllib.error.HTTPError:
            return False
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLCertVerificationError) and ctx is None and len(contexts) > 1:
                continue
            return False
        except Exception:
            return False
    return False


def _base_n(num: int, base: int) -> str:
    if num == 0:
        return "0"
    out = ""
    while num > 0:
        out = BASE62_CHARS[num % base] + out
        num //= base
    return out


def unpack_dean_edwards(html: str) -> list[str]:
    """يفك كتل Dean Edwards p,a,c,k,e,d بدون تنفيذ JavaScript."""
    results: list[str] = []
    for m in PACKER_RE.finditer(html):
        payload = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
        radix = int(m.group(2))
        count = int(m.group(3))
        symtab = m.group(4).split("|")
        if radix < 2 or radix > len(BASE62_CHARS) or count <= 0:
            continue
        table = {}
        for i in range(count - 1, -1, -1):
            key = _base_n(i, radix)
            table[key] = symtab[i] if i < len(symtab) and symtab[i] else key
        unpacked = re.sub(r"\b\w+\b", lambda mm: table.get(mm.group(0), mm.group(0)), payload)
        results.append(unpacked)
    return results


def _origin_referer(url: str) -> str:
    p = urllib.parse.urlparse(url)
    return f"{p.scheme}://{p.netloc}/" if p.scheme and p.netloc else url


def _collect_videos(html: str, referer: str, source: str, out: dict[str, dict]) -> None:
    if not html:
        return
    texts = [clean_text(html)]
    for unpacked in unpack_dean_edwards(html):
        texts.append(clean_text(unpacked))

    for text in texts:
        for match in VIDEO_RE.findall(text):
            url = normalize_url(match)
            if not url or is_ad_or_junk_url(url):
                continue
            if url not in out:
                out[url] = {
                    "url": url,
                    "format": detect_format(url),
                    "referer": referer,
                    "source": source,
                }
        for src in SOURCE_SRC_RE.findall(text):
            full = normalize_url(urllib.parse.urljoin(referer, clean_text(src)))
            if not full or not full.startswith(("http://", "https://")) or is_ad_or_junk_url(full):
                continue
            if VIDEO_RE.search(full) and full not in out:
                out[full] = {
                    "url": full,
                    "format": detect_format(full),
                    "referer": referer,
                    "source": source,
                }
        for href in MEDIA_HREF_RE.findall(text):
            full = normalize_url(urllib.parse.urljoin(referer, clean_text(href)))
            if not full or not full.startswith(("http://", "https://")) or is_ad_or_junk_url(full):
                continue
            if VIDEO_RE.search(full) and full not in out:
                out[full] = {
                    "url": full,
                    "format": detect_format(full),
                    "referer": referer,
                    "source": source,
                }


def _extract_iframes(html: str, base_url: str) -> list[str]:
    found: list[str] = []
    seen = set()
    for raw in IFRAME_SRC_RE.findall(html):
        full = normalize_url(urllib.parse.urljoin(base_url, clean_text(raw)))
        if not full.startswith(("http://", "https://")) or is_ad_or_junk_url(full):
            continue
        if full == normalize_url(base_url):
            continue
        if full not in seen:
            seen.add(full)
            found.append(full)
    return found


def _sort_embeds(embeds: Iterable[str]) -> list[str]:
    """يعطي أولوية لمشغلات okhd و arabhd و cdnplus و mp4plus الأسرع والأكثر استقراراً."""
    def score(u: str) -> int:
        low = u.lower()
        if "okhd." in low:
            return 0
        if "arabhd." in low:
            return 1
        if "cdnplus." in low:
            return 2
        if "mp4plus." in low:
            return 3
        if "albaplayer" in low:
            return 4
        if "film77." in low or "vidoba." in low or "vidmoly." in low:
            return 6
        return 5

    return sorted(dict.fromkeys(embeds), key=score)


def _rank_videos(videos: list[dict]) -> list[dict]:
    def score(item: dict) -> tuple[int, int]:
        url_low = item["url"].lower()
        fmt = item.get("format", "")
        is_master = 0 if "master" in url_low else 1
        fmt_rank = 0 if fmt == "m3u8" else (1 if fmt == "mp4" else 2)
        return (is_master, fmt_rank)

    return sorted(videos, key=score)


def _extract_embed_url(embed_url: str, referer: str, out: dict[str, dict], timeout: int, depth: int = 0) -> None:
    if depth > 2:
        return
    status, final_url, html = fetch_html(embed_url, referer=referer, timeout=timeout)
    if status != 200 or not html:
        return
    _collect_videos(html, final_url, final_url, out)
    # متابعة iframes داخل صفحات مثل albaplayer
    sub_iframes = _sort_embeds(_extract_iframes(html, final_url))
    for sub in sub_iframes[:4]:
        # تجاهل الروابط التي تعيد نفس albaplayer?serv=0
        if "albaplayer" in sub.lower() and "serv=0" in sub.lower():
            continue
        _extract_embed_url(sub, final_url, out, timeout, depth + 1)


def _extract_laroza_or_mycima(page_url: str, out: dict[str, dict], timeout: int) -> None:
    status, final_url, html = follow_meta_refresh(page_url, timeout=timeout)
    if status != 200 or not html:
        return
    parsed = urllib.parse.urlparse(final_url)
    qs = urllib.parse.parse_qs(parsed.query)
    vid = (qs.get("vid") or [""])[0].strip()
    if vid:
        base_origin = f"{parsed.scheme}://{parsed.netloc}"
        # embed.php قد يعطي مشغلًا افتراضيًا لا يطابق الصفحة؛ احتفظ به كاحتياط فقط.
        embed_endpoint = f"{base_origin}/embed.php?vid={urllib.parse.quote(vid)}"
        es, ef, ehtml = fetch_html(embed_endpoint, referer=final_url, timeout=timeout)
        embed_fallback = (ef, ehtml) if es == 200 and ehtml else None

        # play.php هو صفحة المشغل الفعلية ويحمل قائمة كل السيرفرات.
        before_play = len(out)
        play_endpoint = f"{base_origin}/play.php?vid={urllib.parse.quote(vid)}"
        ps, pf, phtml = fetch_html(play_endpoint, referer=final_url, timeout=timeout)
        if ps == 200 and phtml:
            _collect_videos(phtml, pf, pf, out)
            candidates = re.findall(
                r"""https?://[^\s"'<>]+/embed-[A-Za-z0-9_-]+\.html""",
                clean_text(phtml),
                re.IGNORECASE,
            )
            candidates += _extract_iframes(phtml, pf)
            for ifr in _sort_embeds(candidates)[:4]:
                _extract_embed_url(ifr, pf, out, timeout)
        if len(out) == before_play and embed_fallback:
            ef, ehtml = embed_fallback
            _collect_videos(ehtml, ef, ef, out)
            for ifr in _sort_embeds(_extract_iframes(ehtml, ef))[:3]:
                _extract_embed_url(ifr, ef, out, timeout)

    # فحص مباشر إن لم يوجد vid
    _collect_videos(html, final_url, final_url, out)
    for ifr in _sort_embeds(_extract_iframes(html, final_url))[:3]:
        _extract_embed_url(ifr, final_url, out, timeout)


def _extract_qeseh(page_url: str, out: dict[str, dict], timeout: int) -> None:
    status, final_url, html = fetch_html(page_url, timeout=timeout)
    if status != 200 or not html:
        return
    _collect_videos(html, _origin_referer(final_url), final_url, out)
    if out:
        return

    m = re.search(r"""https?://qesen\.net/watch\?post=([A-Za-z0-9+/=_-]+)""", clean_text(html))
    if not m:
        for ifr in _sort_embeds(_extract_iframes(html, final_url))[:3]:
            _extract_embed_url(ifr, _origin_referer(final_url), out, timeout)
            if out:
                return
        return

    post_b64 = m.group(1)
    qesen_url = f"https://qesen.net/watch?post={post_b64}"
    qs, qf, qhtml = fetch_html(qesen_url, referer=final_url, timeout=timeout)
    if qs == 200 and qhtml:
        for ifr in _sort_embeds(_extract_iframes(qhtml, qf))[:3]:
            _extract_embed_url(ifr, _origin_referer(qf), out, timeout)
            if out:
                return

    # احتياطي مباشر عبر فك Base64 لقائمة السيرفرات
    try:
        padded = post_b64 + "=" * (-len(post_b64) % 4)
        payload = json.loads(base64.b64decode(padded).decode("utf-8", errors="replace"))
        for sv in payload.get("servers") or []:
            name = str(sv.get("name") or "").lower()
            sv_id = str(sv.get("id") or "").strip()
            if not sv_id:
                continue
            if "arab" in name and not sv_id.startswith("http"):
                _extract_embed_url(f"https://arabhd.onl/embed-{sv_id}.html", "https://qesen.net/", out, timeout)
                if out:
                    return
    except Exception:
        pass


def _extract_akwam_ss(page_url: str, out: dict[str, dict], timeout: int) -> None:
    status, final_url, html = fetch_html(page_url, timeout=timeout)
    if status != 200 or not html:
        return
    _collect_videos(html, final_url, final_url, out)
    if out:
        return
    watch_links = list(dict.fromkeys(re.findall(r"""https?://[^\s"'<>]+/watch/[^\s"'<>]+""", clean_text(html))))
    for wl in watch_links[:2]:
        ws, wf, whtml = fetch_html(wl, referer=final_url, timeout=timeout)
        if ws == 200 and whtml:
            _collect_videos(whtml, wf, wf, out)
            if out:
                return


def _extract_alooy(page_url: str, out: dict[str, dict], timeout: int) -> None:
    status, final_url, html = fetch_html(page_url, timeout=timeout)
    if status != 200 or not html:
        return
    _collect_videos(html, final_url, final_url, out)
    if out:
        return
    candidates = _extract_iframes(html, final_url)
    candidates += re.findall(r"""https?://[^\s"'<>]+/albaplayer/[^\s"'<>]+""", clean_text(html), re.IGNORECASE)
    for cand in _sort_embeds(candidates)[:3]:
        _extract_embed_url(cand, _origin_referer(final_url), out, timeout)
        if out:
            return


def _extract_generic(page_url: str, out: dict[str, dict], timeout: int) -> None:
    status, final_url, html = follow_meta_refresh(page_url, timeout=timeout)
    if status != 200 or not html:
        return
    origin_ref = _origin_referer(final_url)
    _collect_videos(html, origin_ref, final_url, out)
    if out:
        return
    for ifr in _sort_embeds(_extract_iframes(html, final_url))[:4]:
        _extract_embed_url(ifr, origin_ref, out, timeout)
        if out:
            return


def extract_http(page_url: str, timeout: int = 15) -> list[dict]:
    """يستخرج روابط الفيديو المباشرة عبر HTTP فقط ويعيد قائمة مرتبة بالأفضل."""
    norm = normalize_url(page_url)
    if not norm.startswith(("http://", "https://")):
        return []

    parsed = urllib.parse.urlparse(norm)
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()

    if re.search(rf"\.(?:{EXT_PART})(?:$)", path):
        return [{
            "url": norm,
            "format": detect_format(norm),
            "referer": norm,
            "source": "direct",
        }]

    out: dict[str, dict] = {}
    if "laroza" in host or "mycima" in host or (path.endswith(("/video.php", "/watch.php")) and "vid=" in parsed.query.lower()):
        _extract_laroza_or_mycima(norm, out, timeout)
    elif host.endswith("qeseh.net") or host.endswith("qesen.net"):
        _extract_qeseh(norm, out, timeout)
    elif host.endswith("akwam.ss"):
        _extract_akwam_ss(norm, out, timeout)
    elif host.endswith("alooy.skin"):
        _extract_alooy(norm, out, timeout)
    else:
        _extract_generic(norm, out, timeout)

    return _rank_videos(list(out.values()))


def main() -> int:
    parser = argparse.ArgumentParser(description="استخراج رابط فيديو مباشر عبر HTTP فقط")
    parser.add_argument("url", help="رابط صفحة الحلقة أو الفيلم أو المشغّل")
    parser.add_argument("--timeout", type=int, default=15)
    parser.add_argument("--probe", action="store_true", help="فحص أول رابط مستخرج للتأكد من استجابة الخادم")
    args = parser.parse_args()

    videos = extract_http(args.url, timeout=args.timeout)
    payload = {
        "ok": bool(videos),
        "page_url": args.url,
        "count": len(videos),
        "videos": videos,
    }
    if videos and args.probe:
        top = videos[0]
        payload["probe_ok"] = probe_stream_http(top["url"], referer=top.get("referer", ""), timeout=args.timeout)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if videos else 1


if __name__ == "__main__":
    raise SystemExit(main())
