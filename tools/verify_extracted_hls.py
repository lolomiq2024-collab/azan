"""Second-stage HLS verification for extracted IPTV URLs; never edits app data."""
import json
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "channels" / "iptv_extraction_results.json"
OUTPUT = ROOT / "channels" / "hls_extracted_verification.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
TIMEOUT = 18
MAX_PER_CHANNEL = 40


def request(url, referer=""):
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            return {"status": res.status, "url": res.geturl(),
                    "type": res.headers.get("Content-Type", ""),
                    "body": res.read(1024 * 1024), "error": None}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "url": e.geturl(), "type": "",
                "body": b"", "error": str(e)}
    except Exception as e:
        return {"status": None, "url": url, "type": "",
                "body": b"", "error": f"{type(e).__name__}: {e}"}


def find_urls(obj, found):
    if isinstance(obj, dict):
        for value in obj.values():
            find_urls(value, found)
    elif isinstance(obj, list):
        for value in obj:
            find_urls(value, found)
    elif isinstance(obj, str) and obj.startswith(("http://", "https://")):
        p = urllib.parse.urlsplit(obj)
        if p.path.lower().endswith(".m3u8"):
            found.append(obj)


def parse_attrs(line):
    return dict((k, v.strip('"')) for k, v in
                re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line))


def choose_variant(lines):
    variants = []
    for i, line in enumerate(lines[:-1]):
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = parse_attrs(line.split(":", 1)[1])
            uri = lines[i + 1]
            if uri.startswith("#"):
                continue
            resolution = attrs.get("RESOLUTION", "")
            height = int(resolution.split("x")[-1]) if re.search(r"x\\d+", resolution) else None
            bandwidth = int(attrs.get("AVERAGE-BANDWIDTH", attrs.get("BANDWIDTH", "0")) or 0)
            variants.append({"uri": uri, "height": height, "bandwidth": bandwidth})
    if not variants:
        return None
    under = [v for v in variants if v["height"] and v["height"] <= 480]
    return min(under, key=lambda v: (-(v["height"] or 0), v["bandwidth"])) if under else min(
        variants, key=lambda v: (v["height"] or 9999, v["bandwidth"]))


def verify(url):
    first = request(url)
    row = {"url": url, "http_status": first["status"], "content_type": first["type"],
           "manifest_valid": False, "playlist_type": None, "selected_variant": None,
           "selected_height": None, "child_playlist_valid": None,
           "first_segment_reachable": None, "passed": False, "error": first["error"]}
    if not first["status"] or not 200 <= first["status"] < 300:
        return row
    body = first["body"].decode("utf-8-sig", "replace")
    lines = [x.strip() for x in body.splitlines() if x.strip()]
    if not lines or lines[0] != "#EXTM3U":
        row["error"] = "HTTP response is not an HLS manifest (#EXTM3U missing)"
        return row
    row["manifest_valid"] = True
    master = any(x.startswith("#EXT-X-STREAM-INF:") for x in lines)
    row["playlist_type"] = "master" if master else "media"
    media_url = first["url"]
    media_lines = lines
    if master:
        variant = choose_variant(lines)
        if not variant:
            row["error"] = "Master playlist has no variants"
            return row
        media_url = urllib.parse.urljoin(first["url"], variant["uri"])
        row["selected_variant"] = media_url
        row["selected_height"] = variant["height"]
        child = request(media_url, first["url"])
        child_text = child["body"].decode("utf-8-sig", "replace")
        media_lines = [x.strip() for x in child_text.splitlines() if x.strip()]
        row["child_playlist_valid"] = bool(child["status"] and 200 <= child["status"] < 300
                                           and media_lines and media_lines[0] == "#EXTM3U")
        if not row["child_playlist_valid"]:
            row["error"] = "Selected variant playlist could not be read as HLS"
            return row
    else:
        row["child_playlist_valid"] = True
    segment = next((x for x in media_lines if not x.startswith("#")), None)
    if not segment:
        row["error"] = "Media playlist contains no segment URI"
        return row
    seg_url = urllib.parse.urljoin(media_url, segment)
    probe = request(seg_url, media_url)
    row["first_segment_reachable"] = bool(probe["status"] and 200 <= probe["status"] < 300
                                          and len(probe["body"]) > 0)
    row["segment_status"] = probe["status"]
    row["passed"] = row["manifest_valid"] and row["child_playlist_valid"] and row["first_segment_reachable"]
    if not row["passed"]:
        row["error"] = probe["error"] or "First media segment was not readable"
    return row


def main():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    report = []
    for channel in data:
        urls = []
        find_urls(channel.get("videos", []), urls)
        # Include source_url only if it is itself an HLS URL.
        find_urls(channel.get("source_url", ""), urls)
        unique = list(dict.fromkeys(urls))[:MAX_PER_CHANNEL]
        results = [verify(url) for url in unique]
        report.append({"id": channel.get("id"), "name": channel.get("name"),
                       "m3u8_candidates": len(unique), "checked": len(results),
                       "passed": sum(1 for x in results if x["passed"]),
                       "results": results})
        print(f"{channel.get('name')}: {len(unique)} قوائم M3U8، "
              f"{sum(1 for x in results if x['passed'])} اجتازت")
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
