"""تشغيل المستخرج الحالي على صفحات قنوات IPTV التجريبية دون تعديل بيانات التطبيق."""
import json
from pathlib import Path

from extractor import extract_live_links

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "channels" / "iptv_sources.json"
OUTPUT = ROOT / "channels" / "iptv_extraction_results.json"


def main():
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    results = []
    for index, item in enumerate(sources, start=1):
        name = item["name"]
        url = item["url"]
        print(f"[{index}/{len(sources)}] استخراج: {name}", flush=True)
        result = extract_live_links(
            url,
            wait_seconds=12,
            headless=True,
            max_embeds=15,
        )
        results.append({
            "id": item["id"],
            "name": name,
            "source_url": url,
            "total_found": result.get("total_found", 0),
            "videos": result.get("videos", []),
            "note": result.get("note"),
            "error": result.get("error"),
            "embeds_checked": result.get("embeds_checked", []),
        })
        print(f"    الروابط المستخرجة: {result.get('total_found', 0)}", flush=True)

    OUTPUT.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\\n",
        encoding="utf-8",
    )
    success = sum(1 for item in results if item["total_found"] > 0)
    print(f"انتهى الفحص: {success}/{len(results)} صفحة أنتجت روابط.")
    print(f"ملف النتائج: {OUTPUT}")


if __name__ == "__main__":
    main()
