"""Verify extracted HLS URLs without changing application channel data."""
import json
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "channels" / "links_to_verify.json"
OUTPUT = ROOT / "channels" / "hls_link_verification.json"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
TIMEOUT = 20


def request(url, referer, byte_range=None):
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    if byte_range:
        headers["Range"] = byte_range
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            data = res.read(1024 * 1024)
            return {
                "ok": 200 <= res.status < 300,
                "status": res.status,
                "final_url": res.geturl(),
                "content_type": res.headers.get("Content-Type", ""),
                "bytes_read": len(data),
                "body": data,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "final_url": exc.geturl(),
                "content_type": exc.headers.get("Content-Type", ""),
                "bytes_read": 0, "body": b"", "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "status": None, "final_url": url,
                "content_type": "", "bytes_read": 0, "body": b"",
                "error": f"{type(exc).__name__}: {exc}"}


def resolve_uri(base, line):
    return urllib.parse.urljoin(base, line.strip())


def verify(item):
    url = item["url"]
    referer = item.get("referer", "")
    first = request(url, referer)
    result = {
        "name": item["name"], "url": url,
        "http_status": first["status"], "final_url": first["final_url"],
        "content_type": first["content_type"],
        "manifest_valid": False, "playlist_type": None,
        "variant_count": 0, "segment_test": None,
        "passed": False, "error": first["error"],
    }
    if not first["ok"]:
        return result

    body = first["body"].decode("utf-8-sig", errors="replace")
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        result["error"] = "HTTP response received, but body is not an HLS playlist (#EXTM3U missing)."
        return result

    result["manifest_valid"] = True
    is_master = any(line.startswith("#EXT-X-STREAM-INF") for line in lines)
    result["playlist_type"] = "master" if is_master else "media"
    candidates = []
    if is_master:
        for i, line in enumerate(lines[:-1]):
            if line.startswith("#EXT-X-STREAM-INF"):
                next_line = lines[i + 1]
                if not next_line.startswith("#"):
                    candidates.append(next_line)
        result["variant_count"] = len(candidates)
    else:
        candidates = [line for line in lines if not line.startswith("#")]

    if not candidates:
        result["error"] = "Valid HLS manifest, but no variant or media segment URI was found."
        return result

    target = resolve_uri(first["final_url"], candidates[0])
    probe = request(target, referer or first["final_url"], "bytes=0-1023")
    result["segment_test"] = {
        "url": target, "http_status": probe["status"],
        "content_type": probe["content_type"],
        "bytes_read": probe["bytes_read"], "error": probe["error"],
        "reachable": probe["ok"] and probe["bytes_read"] > 0,
    }
    result["passed"] = result["manifest_valid"] and result["segment_test"]["reachable"]
    if not result["passed"] and not result["error"]:
        result["error"] = "Playlist was valid, but the first referenced stream resource could not be read."
    return result


def main():
    items = json.loads(INPUT.read_text(encoding="utf-8"))
    results = [verify(item) for item in items]
    # Flag shared URLs explicitly; technical availability does not prove channel identity.
    counts = {}
    for item in results:
        counts[item["url"]] = counts.get(item["url"], 0) + 1
    for item in results:
        item["duplicate_url_in_test_set"] = counts[item["url"]] > 1
        item["channel_identity_confirmed"] = False
    OUTPUT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    for item in results:
        print(json.dumps({k: v for k, v in item.items() if k != "segment_test"},
                         ensure_ascii=False))
        print("SEGMENT:", json.dumps(item["segment_test"], ensure_ascii=False))
    print(f"Verification report written to {OUTPUT}")
    # Keep workflow green so the report is uploaded even if URLs fail.
    return 0


if __name__ == "__main__":
    sys.exit(main())
