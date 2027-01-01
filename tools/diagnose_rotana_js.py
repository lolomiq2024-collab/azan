"""تشخيص تحميل مشغل روتانا سينما عبر JavaScript دون تعديل المستخرج العام."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SOURCES = json.loads((ROOT / "channels" / "iptv_sources.json").read_text(encoding="utf-8"))
TARGET = next(x for x in SOURCES if x["id"] == "rotana_cinema")
URL = TARGET["url"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
INTERESTING = re.compile(r"(m3u8|mpd|manifest|stream|playback|live|graphql|/api/|\.mp4)", re.I)
SECRET = re.compile(r"(token|auth|key|sig|signature|session|cookie|password|jwt|expires)", re.I)

def safe_data(value, key=""):
    if SECRET.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): safe_data(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_data(v, key) for v in value[:80]]
    if isinstance(value, str):
        if value.startswith(("http://", "https://")):
            return safe_url(value)
        return value[:1200]
    return value

def safe_url(value):
    try:
        p = urlsplit(value)
        query = [(k, "[REDACTED]") for k, v in parse_qsl(p.query, keep_blank_values=True)]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(query), ""))
    except Exception:
        return "[unavailable]"

events = []
def record(kind, url, status=None, content_type=None, resource_type=None, note=None):
    if not url or not url.startswith(("http://", "https://")):
        return
    safe = safe_url(url)
    if INTERESTING.search(url) or kind in ("failed", "console-error", "page-error"):
        item = {"kind": kind, "url": safe}
        if status is not None: item["status"] = status
        if content_type: item["content_type"] = content_type[:160]
        if resource_type: item["resource_type"] = resource_type
        if note: item["note"] = str(note)[:240]
        if item not in events:
            events.append(item)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(user_agent=UA, viewport={"width": 1365, "height": 900})
    page = context.new_page()
    page.on("request", lambda req: record("request", req.url, resource_type=req.resource_type))
    page.on("requestfailed", lambda req: record("failed", req.url, resource_type=req.resource_type, note=req.failure))
    def on_response(res):
        record("response", res.url, status=res.status,
               content_type=res.headers.get("content-type"), resource_type=res.request.resource_type)
        if "/api/channel/" in res.url or "embed.hibridstreaming.com/" in res.url:
            try:
                payload = res.json()
                events.append({"kind": "json-response", "url": safe_url(res.url),
                               "status": res.status, "data": safe_data(payload)})
            except Exception:
                pass
    page.on("response", on_response)
    page.on("console", lambda msg: record("console-error", page.url, note=msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: record("page-error", page.url, note=exc))
    page.add_init_script("""() => {
      const original = URL.createObjectURL;
      URL.createObjectURL = function(obj) {
        try { window.__azanBlobTypes = (window.__azanBlobTypes || []).concat(obj && obj.type || 'unknown'); } catch(e) {}
        return original.apply(this, arguments);
      };
    }""")
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(12000)
        # The supplied URL is a SPA route; allow its hash route and delayed player scripts to settle.
        page.wait_for_timeout(8000)
        for selector in ["button[aria-label*='play' i]", "button[title*='play' i]",
                         ".jw-icon-display", ".vjs-big-play-button",
                         ".plyr__control--overlaid"]:
            try:
                locator = page.locator(selector).first
                if locator.is_visible(timeout=700):
                    locator.click(timeout=1500)
                    page.wait_for_timeout(5000)
                    break
            except Exception:
                pass
        try:
            resources = page.evaluate("""() => performance.getEntriesByType('resource')
              .map(x => ({name:x.name, initiatorType:x.initiatorType, duration:Math.round(x.duration)}))""")
            for item in resources:
                record("performance", item["name"], resource_type=item.get("initiatorType"),
                       note=f"duration_ms={item.get('duration')}")
        except Exception:
            pass
        try:
            state = page.evaluate("""() => ({
              url: location.href.split('?')[0],
              title: document.title,
              readyState: document.readyState,
              videos: [...document.querySelectorAll('video')].map(v => ({
                currentSrc: v.currentSrc ? v.currentSrc.split('?')[0] : '',
                src: v.getAttribute('src') || '',
                readyState: v.readyState, networkState: v.networkState,
                paused: v.paused, width: v.videoWidth, height: v.videoHeight
              })),
              iframes: [...document.querySelectorAll('iframe')].map(f => f.src.split('?')[0]).slice(0,20),
              blobTypes: window.__azanBlobTypes || []
            })""")
        except Exception as exc:
            state = {"inspection_error": str(exc)[:200]}
        result = {"channel_id": TARGET["id"], "page_url": safe_url(URL),
                  "final_url": safe_url(page.url), "player_state": state,
                  "event_count": len(events), "events": events[:500]}
    except Exception as exc:
        result = {"channel_id": TARGET["id"], "page_url": safe_url(URL),
                  "fatal_error": str(exc)[:500], "events": events[:500]}
    finally:
        browser.close()

out = ROOT / "channels" / "rotana_js_diagnostics.json"
out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"channel_id": result.get("channel_id"), "event_count": result.get("event_count"),
                  "player_state": result.get("player_state"), "fatal_error": result.get("fatal_error"),
                  "output": str(out)}, ensure_ascii=False, indent=2))
