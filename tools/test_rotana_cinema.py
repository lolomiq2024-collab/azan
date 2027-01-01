"""اختبار معزول لقناة روتانا سينما مصر فقط."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from extractor import extract_live_links

sources = json.loads((ROOT / "channels" / "iptv_sources.json").read_text(encoding="utf-8"))
channel = next(item for item in sources if item["id"] == "rotana_cinema")
print(f"اختبار القناة وحدها: {channel['name']}", flush=True)
result = extract_live_links(
    channel["url"],
    wait_seconds=20,
    headless=True,
    max_embeds=12,
)
row = {
    "id": channel["id"],
    "name": channel["name"],
    "source_url": result.get("source_url", channel["url"]),
    "total_found": result.get("total_found", len(result.get("videos", []))),
    "videos": result.get("videos", []),
    "note": result.get("note"),
    "error": result.get("error"),
    "embeds_checked": result.get("embeds_checked", []),
}
output = ROOT / "channels" / "iptv_extraction_results.json"
output.write_text(json.dumps([row], ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
print(f"الروابط المكتشفة: {row['total_found']}", flush=True)
print(f"نتيجة القناة: {output}", flush=True)
