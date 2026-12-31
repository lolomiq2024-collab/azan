"""تشغيل مستخرج IPTV لكل قناة بمهلة مستقلة، دون تعديل بيانات التطبيق."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "channels" / "iptv_sources.json"
OUTPUT = ROOT / "channels" / "iptv_extraction_results.json"
EXTRACTOR = ROOT / "tools" / "extractor.py"
CHANNEL_TIMEOUT = 60


def extract_one(item):
    """يشغّل المستخرج في عملية منفصلة حتى لا تعطل صفحة بطيئة بقية القنوات."""
    with tempfile.TemporaryDirectory(prefix="iptv-extract-") as workdir:
        command = [
            sys.executable,
            str(EXTRACTOR),
            item["url"],
            "--wait", "5",
            "--max-embeds", "8",
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=CHANNEL_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "total_found": 0,
                "videos": [],
                "error": f"تجاوزت القناة مهلة الفحص ({CHANNEL_TIMEOUT} ثانية)، وتم الانتقال للقناة التالية.",
                "note": "انتهت المهلة دون تعطيل بقية القنوات.",
            }

        result_file = Path(workdir) / "extracted_videos.json"
        if not result_file.exists():
            return {
                "total_found": 0,
                "videos": [],
                "error": f"لم يُنتج المستخرج ملف نتائج (رمز الخروج: {completed.returncode}).",
                "note": completed.stdout[-1500:],
            }

        try:
            result = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "total_found": 0,
                "videos": [],
                "error": f"تعذرت قراءة نتيجة المستخرج: {exc}",
            }

        if completed.returncode != 0:
            result["error"] = result.get("error") or (
                f"انتهى المستخرج برمز خروج {completed.returncode}."
            )
        return result


def main():
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    results = []
    for index, item in enumerate(sources, start=1):
        print(f"[{index}/{len(sources)}] استخراج: {item['name']}", flush=True)
        result = extract_one(item)
        videos = result.get("videos", [])
        row = {
            "id": item["id"],
            "name": item["name"],
            "source_url": result.get("source_url", item["url"]),
            "total_found": result.get("total_found", len(videos)),
            "videos": videos,
            "note": result.get("note"),
            "error": result.get("error"),
            "embeds_checked": result.get("embeds_checked", []),
        }
        results.append(row)
        print(
            f"    الروابط المستخرجة: {row['total_found']}"
            + (f" — {row['error']}" if row["error"] else ""),
            flush=True,
        )

    OUTPUT.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    success = sum(1 for item in results if item["total_found"] > 0)
    print(f"انتهى الفحص: {success}/{len(results)} صفحة أنتجت روابط.")
    print(f"ملف النتائج: {OUTPUT}")


if __name__ == "__main__":
    main()
