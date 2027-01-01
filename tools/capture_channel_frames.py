"""Capture representative HLS frames for visual channel-identity review.

This is a diagnostic only: a reachable frame does not by itself confirm channel identity.
"""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "channels" / "hls_extracted_verification.json"
VERIFY_LIST = ROOT / "channels" / "links_to_verify.json"
OUT_DIR = ROOT / "artifacts" / "channel_frames"
OUT_REPORT = ROOT / "channels" / "channel_frame_capture.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


def main():
    results = json.loads(REPORT.read_text(encoding="utf-8"))
    refs = json.loads(VERIFY_LIST.read_text(encoding="utf-8"))
    referers = {x["name"]: x.get("referer", "") for x in refs}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary = []
    for channel in results:
        passed = next((x for x in channel.get("results", []) if x.get("passed")), None)
        if not passed:
            summary.append({"id": channel.get("id"), "name": channel.get("name"),
                            "captured": False, "identity_confirmed": False,
                            "error": "No technically passing HLS candidate"})
            continue
        url = passed.get("selected_variant") or passed["url"]
        referer = referers.get(channel.get("name"), "")
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", channel.get("id", "channel"))
        output = OUT_DIR / f"{safe_id}.jpg"
        headers = f"User-Agent: {UA}\\r\\n"
        if referer:
            headers += f"Referer: {referer}\\r\\n"
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
               "-rw_timeout", "20000000", "-headers", headers, "-i", url,
               "-an", "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "4",
               str(output)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
            ok = proc.returncode == 0 and output.exists() and output.stat().st_size > 1000
            summary.append({"id": channel.get("id"), "name": channel.get("name"),
                            "url_tested": url, "captured": ok,
                            "frame": str(output.relative_to(ROOT)) if ok else None,
                            "identity_confirmed": False,
                            "error": None if ok else (proc.stderr[-1200:] or "No frame produced")})
        except subprocess.TimeoutExpired:
            summary.append({"id": channel.get("id"), "name": channel.get("name"),
                            "url_tested": url, "captured": False,
                            "identity_confirmed": False, "error": "FFmpeg capture timed out"})
    OUT_REPORT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    for row in summary:
        print(f"{row['name']}: {'frame captured' if row['captured'] else 'no frame'}; "
              "identity pending visual review")
    print(f"Report: {OUT_REPORT}")


if __name__ == "__main__":
    main()
