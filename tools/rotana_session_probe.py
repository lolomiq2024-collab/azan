#!/usr/bin/env python3
"""Probe Rotana's live HLS URL as requested by its own page, preserving query parameters and session cookies."""
import json
from urllib.parse import urlsplit, parse_qsl
from playwright.sync_api import sync_playwright

TARGET = "https://rotana.net/ar/channels?tz=-180/channels#/live/rotana-cinemamasr"
UA = ("Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")

def safe_url(url):
    p = urlsplit(url)
    pairs = parse_qsl(p.query, keep_blank_values=True)
    return {
        "origin_path": f"{p.scheme}://{p.netloc}{p.path}",
        "query_parameter_count": len(pairs),
        "query_keys": [k for k, _ in pairs],
        "query_value_lengths": [len(v) for _, v in pairs],
    }

def inspect_response(response, case):
    body = response.body()
    text = body[:65536].decode("utf-8", "replace")
    headers = response.headers
    return {
        "case": case,
        "status": response.status,
        "final_url": safe_url(response.url),
        "content_type": headers.get("content-type", ""),
        "bytes_read": len(body),
        "looks_like_hls": "#EXTM3U" in text,
        "has_variant": "#EXT-X-STREAM-INF" in text,
        "has_segments": "#EXTINF" in text,
        "server": headers.get("server", ""),
        "error_page_excerpt": " ".join(__import__("re").sub(r"<[^>]+>", " ", text).split())[:1200] if response.status >= 400 else "",
    }

def main():
    captured = {}
    page_errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=UA,
            service_workers="allow",
            viewport={"width": 1365, "height": 900},
        )
        page = context.new_page()

        def on_request(req):
            host = urlsplit(req.url).netloc.lower()
            path = urlsplit(req.url).path.lower()
            if "hibridcdn.net" in host and ".m3u8" in path and "url" not in captured:
                try:
                    captured["url"] = req.url
                    captured["headers"] = req.all_headers()
                    captured["resource_type"] = req.resource_type
                except Exception as exc:
                    page_errors.append("capture: " + str(exc)[:180])

        page.on("request", on_request)
        page.on("pageerror", lambda exc: page_errors.append(str(exc)[:180]))
        try:
            page.goto(TARGET, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(25000)
            if not captured.get("url"):
                print(json.dumps({
                    "target": "Rotana Cinema Egypt",
                    "captured_hls_request": False,
                    "page_errors": page_errors[:5],
                    "note": "No HLS request to the expected CDN was observed."
                }, ensure_ascii=False, indent=2))
                return

            original = captured["headers"]
            # BrowserContext.request shares this context's cookie jar. Do not log or manually print cookies.
            common = {"User-Agent": original.get("user-agent", UA),
                      "Accept": original.get("accept", "*/*")}
            referer = original.get("referer", "https://rotana.net/")
            origin = original.get("origin", "https://rotana.net")
            full = {k: v for k, v in original.items()
                    if k.lower() in ("referer", "origin", "user-agent", "accept",
                                     "accept-language", "sec-fetch-dest",
                                     "sec-fetch-mode", "sec-fetch-site")}
            cases = [
                ("exact_url_minimal_headers", common),
                ("exact_url_referer_origin", {**common, "Referer": referer, "Origin": origin}),
                ("exact_url_captured_browser_headers", full),
            ]
            results = []
            for name, headers in cases:
                try:
                    response = context.request.get(
                        captured["url"], headers=headers, timeout=20000
                    )
                    results.append(inspect_response(response, name))
                except Exception as exc:
                    results.append({"case": name, "error": type(exc).__name__ + ": " + str(exc)[:220]})

            print(json.dumps({
                "target": "Rotana Cinema Egypt",
                "captured_hls_request": True,
                "request": {
                    **safe_url(captured["url"]),
                    "resource_type": captured.get("resource_type"),
                    "has_referer": bool(original.get("referer")),
                    "has_origin": bool(original.get("origin")),
                    "has_cookie_in_browser_request": bool(original.get("cookie")),
                    "has_user_agent": bool(original.get("user-agent")),
                },
                "results": results,
                "page_errors": page_errors[:5],
                "note": "Query values and cookies are intentionally omitted from this report."
            }, ensure_ascii=False, indent=2))
        finally:
            context.close()
            browser.close()

if __name__ == "__main__":
    main()
