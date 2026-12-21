#!/usr/bin/env python3
"""يشغّل batch_extract على بلاطة واحدة فقط.

يقرأ تصنيف TMDB من ملفات sections، ويترك كل بلاطة في ملف مستقل.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANNELS = ROOT / "channels"

TILES = {
    "series-arabic": ("series", "arabic", "series_list.json", "/tmp/no-movies.json"),
    "series-turkish": ("series", "turkish", "series_list.json", "/tmp/no-movies.json"),
    "series-kids": ("series", "kids", "series_list.json", "/tmp/no-movies.json"),
    "movies-arabic": ("movies", "arabic", "extract_list.json", "/tmp/no-series.json"),
    "movies-foreign": ("movies", "foreign", "extract_list.json", "/tmp/no-series.json"),
    "movies-kids": ("movies", "kids", "extract_list.json", "/tmp/no-series.json"),
}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def ids_for_tile(tile: str) -> list[str]:
    kind, section, source, _ = TILES[tile]
    section_file = CHANNELS / ("series_sections.json" if kind == "series" else "vod_sections.json")
    data = read_json(section_file)
    mapping = {str(k): str(v) for k, v in data.get("items", {}).items()}
    # الفيلم غير المسجَّل في الأقسام يظهر في التطبيق ضمن القسم الافتراضي،
    # فيجب أن يُستخرج رابطه مع تلك البلاطة.
    if kind == "movies":
        default = str(data.get("default") or "foreign")
        for item in read_json(CHANNELS / source) or []:
            mapping.setdefault(str(item.get("tmdb") or ""), default)
        mapping.pop("", None)
    return [tmdb for tmdb, value in mapping.items() if value == section]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tile", choices=sorted(TILES), required=True)
    p.add_argument("--safety-minutes", type=float, required=True)
    p.add_argument("--max-minutes", type=float, default=150)
    p.add_argument("--wait", type=int, default=5)
    p.add_argument("--page-timeout", type=int, default=20)
    p.add_argument("--force", action="store_true")
    p.add_argument("--keys-file", default="", help="ملف JSON يحوي مفاتيح الحلقات المطلوبة فقط")
    args = p.parse_args()

    kind, _section, input_file, empty_series_file = TILES[args.tile]
    ids = ids_for_tile(args.tile)
    if not ids:
        print(f"لا توجد عناصر في البلاطة {args.tile}")
        return 0

    output = CHANNELS / "links" / f"{args.tile}.json"
    cmd = [
        sys.executable, "tools/batch_extract.py",
        "--input", "channels/extract_list.json",
        "--series-input", f"channels/{input_file}" if kind == "series" else empty_series_file,
        "--output", str(output.relative_to(ROOT)),
        "--tmdb", ",".join(ids),
        "--safety-minutes", str(args.safety_minutes),
        "--wait", str(args.wait),
        "--page-timeout", str(args.page_timeout),
        "--max-minutes", str(args.max_minutes),
        "--skip-alive-check",
        "--adaptive-safety",
    ]
    if args.keys_file:
        cmd.extend(["--keys-file", args.keys_file])
    if args.force:
        cmd.append("--force")
    print(f"تشغيل البلاطة {args.tile}: {len(ids)} معرفًا", flush=True)
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
