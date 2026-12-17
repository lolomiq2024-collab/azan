#!/usr/bin/env python3
"""إدارة ملفات روابط البلاطات مع الحفاظ على الملفات التجميعية القديمة.

كل بلاطة تملك ملفًا مستقلًا في channels/links/، بينما links.json و
links_fast.json يبقيان ملفات توافق يقرأها الإصدار الحالي من التطبيق.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANNELS = ROOT / "channels"
LINKS_DIR = CHANNELS / "links"

# معرفات البلاطات الحالية كما تعرضها ملفات sections.
TILES = {
    "series-arabic": ("series", "arabic"),
    "series-turkish": ("series", "turkish"),
    "series-kids": ("series", "kids"),
    "movies-arabic": ("movies", "arabic"),
    "movies-foreign": ("movies", "foreign"),
    "movies-kids": ("movies", "kids"),
}


def load(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"تعذر قراءة {path}: {exc}")


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def section_maps():
    result = {}
    for kind, filename in (("series", "series_sections.json"), ("movies", "vod_sections.json")):
        data = load(CHANNELS / filename, {})
        result[kind] = {str(k): str(v) for k, v in (data.get("items") or {}).items()}
        result[kind]["__default__"] = str(data.get("default") or ("arabic" if kind == "series" else "foreign"))
    return result


def tile_for_entry(key: str, entry: dict, maps: dict) -> str | None:
    if key.startswith("tv_") or entry.get("type") == "tv":
        kind, default = "series", "arabic"
        tmdb = str(entry.get("tmdb", ""))
        section = maps[kind].get(tmdb, default)
    else:
        kind, default = "movies", "foreign"
        tmdb = str(entry.get("tmdb", ""))
        section = maps[kind].get(tmdb, default)
    tile = f"{kind}-{section}"
    return tile if tile in TILES else None


def split_one(source_name: str) -> None:
    source = load(CHANNELS / source_name, {})
    items = source.get("items", {}) if isinstance(source, dict) else {}
    maps = section_maps()
    grouped = {tile: {} for tile in TILES}
    for key, entry in items.items():
        if not isinstance(entry, dict):
            continue
        tile = tile_for_entry(str(key), entry, maps)
        if tile:
            grouped[tile][key] = entry
    for tile, tile_items in grouped.items():
        out = {
            "version": 1,
            "tile": tile,
            "updated_at": source.get("updated_at", "") if isinstance(source, dict) else "",
            "total": len(tile_items),
            "items": tile_items,
        }
        dump(LINKS_DIR / f"{tile}.json", out)


def merge_one(output_name: str) -> None:
    merged = {}
    newest = ""
    for tile in TILES:
        data = load(LINKS_DIR / f"{tile}.json", {})
        if not isinstance(data, dict):
            continue
        newest = max(newest, str(data.get("updated_at", "")))
        for key, entry in (data.get("items") or {}).items():
            if isinstance(entry, dict):
                merged[key] = entry
    out = {"updated_at": newest, "total": len(merged), "items": merged}
    dump(CHANNELS / output_name, out)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("split")
    s.add_argument("--source", default="links.json")
    m = sub.add_parser("merge")
    m.add_argument("--output", default="links.json")
    args = p.parse_args()
    if args.command == "split":
        split_one(args.source)
    else:
        merge_one(args.output)


if __name__ == "__main__":
    main()
