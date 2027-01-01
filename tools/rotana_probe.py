#!/usr/bin/env python3
"""تشخيص معزول لمشغل Rotana CinemaMasr؛ لا يكتب روابط إلى ملفات التطبيق."""
import json
import re
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

TARGET = "https://rotana.net/ar/channels?tz=-180/channels#/live/rotana-cinemamasr"
MEDIA = re.compile(r"\\.(m3u8|mpd|mp4|m4v|ts|aac|mp3)(?:$|[?#])", re.I)
events = []

def safe_url(value):
    p = urlsplit(value)
    return f"{p.scheme}://{p.netloc}{p.path}"

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            service_workers="allow",
            viewport={"width": 1365, "height": 900},
        )
        page = context.new_page()

        def on_request(req):
            if MEDIA.search(req.url):
                try:
                    h = req.all_headers()
                except Exception:
                    h = {}
                events.append({
                    "event": "request",
                    "url": safe_url(req.url),
                    "resource_type": req.resource_type,
                    "referer": bool(h.get("referer")),
                    "origin": bool(h.get("origin")),
                    "cookie": bool(h.get("cookie")),
                    "user_agent": bool(h.get("user-agent")),
                })

        def on_response(resp):
            if MEDIA.search(resp.url) or "mpegurl" in resp.headers.get("content-type", "").lower():
                events.append({
                    "event": "response",
                    "url": safe_url(resp.url),
                    "status": resp.status,
                    "content_type": resp.headers.get("content-type", ""),
                })

        def on_failed(req):
            if MEDIA.search(req.url):
                events.append({
                    "event": "request_failed",
                    "url": safe_url(req.url),
                    "failure": req.failure,
                })

        context.on("request", on_request)
        context.on("response", on_response)
        context.on("requestfailed", on_failed)

        errors, console_errors = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)[:300]))
        page.on("console", lambda msg: console_errors.append(msg.text[:250]) if msg.type == "error" else None)
        try:
            page.goto(TARGET, wait_until="domcontentloaded", timeout=45000)
            initial_hash = page.evaluate("location.hash")
            page.wait_for_timeout(12000)
            for frame in list(page.frames):
                for selector in [
                    ".jw-icon-display", ".vjs-big-play-button",
                    ".plyr__control--overlaid", "button[aria-label*='play' i]",
                    "[title*='play' i]"
                ]:
                    try:
                        frame.locator(selector).first.click(timeout=1200, force=True)
                        break
                    except Exception:
                        pass
                try:
                    frame.evaluate("""() => document.querySelectorAll('video').forEach(v => {
                        v.muted = true; const p = v.play(); if (p) p.catch(() => {});
                    })""")
                except Exception:
                    pass
            page.wait_for_timeout(18000)
            frames = [{"url": safe_url(f.url), "name": f.name} for f in page.frames]
            videos = page.evaluate("""() => [...document.querySelectorAll('video')].map(v => ({
                currentSrc: v.currentSrc ? (() => { const u = new URL(v.currentSrc); return u.origin + u.pathname; })() : "",
                readyState: v.readyState, paused: v.paused, currentTime: v.currentTime,
                networkState: v.networkState, errorCode: v.error ? v.error.code : null
            }))""")
            result = {
                "target": TARGET,
                "initial_hash": initial_hash,
                "final_hash": page.evaluate("location.hash"),
                "title": page.title(),
                "final_url": safe_url(page.url),
                "frames": frames,
                "videos": videos,
                "network": events,
                "page_errors": errors[:10],
                "console_errors": console_errors[:10],
            }
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            context.close()
            browser.close()

if __name__ == "__main__":
    main()
