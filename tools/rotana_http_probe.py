#!/usr/bin/env python3
"""HTTP-only probe for the Rotana Cinema Egypt HLS endpoint; no app/channel files are changed."""
import json
import urllib.request
import urllib.error

URL = "https://rotana.hibridcdn.net/rotananet/cinemamasr_net-7Y83PP5adWixDF93/playlist.m3u8"
CASES = {
    "baseline": {},
    "referer": {"Referer": "https://rotana.net/"},
    "referer_origin": {"Referer": "https://rotana.net/", "Origin": "https://rotana.net"},
}
UA = "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36"

def main():
    results = []
    for name, extra in CASES.items():
        headers = {"User-Agent": UA, "Accept": "*/*"}
        headers.update(extra)
        req = urllib.request.Request(URL, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                body = response.read(8192)
                text = body.decode("utf-8", "replace")
                results.append({
                    "case": name, "status": response.status,
                    "content_type": response.headers.get("Content-Type", ""),
                    "bytes_read": len(body),
                    "looks_like_hls": "#EXTM3U" in text,
                    "has_variant_or_segment": "#EXT-X-STREAM-INF" in text or "#EXTINF" in text,
                    "preview": [line[:180] for line in text.splitlines()[:8]],
                })
        except urllib.error.HTTPError as e:
            results.append({"case": name, "status": e.code, "reason": str(e.reason)})
        except Exception as e:
            results.append({"case": name, "error": type(e).__name__ + ": " + str(e)[:240]})
    print(json.dumps({"target": "Rotana Cinema Egypt", "results": results}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
