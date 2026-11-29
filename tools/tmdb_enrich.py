#!/usr/bin/env python3
"""يقرأ channels/extract_list.json ويجلب من TMDB معلومات العناصر التي فيها "tmdb"،
ويكتبها في channels/vod_meta.json. المفتاح من متغير البيئة TMDB_API_KEY (مفتاح v3 أو رمز v4)."""
import json
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = os.path.join(ROOT, "channels", "extract_list.json")
META = os.path.join(ROOT, "channels", "vod_meta.json")


def fetch(key, kind, ident, language):
    query = {"language": language}
    headers = {"Accept": "application/json"}
    if len(key) > 40:
        headers["Authorization"] = "Bearer " + key
    else:
        query["api_key"] = key
    url = "https://api.themoviedb.org/3/%s/%d?%s" % (kind, ident, urllib.parse.urlencode(query))
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.load(r)


def describe(key, kind, ident):
    d = fetch(key, kind, ident, "ar")
    overview = d.get("overview") or fetch(key, kind, ident, "en-US").get("overview", "")
    rating = d.get("vote_average") or 0
    return {
        "title": d.get("title") or d.get("name") or "",
        "year": (d.get("release_date") or d.get("first_air_date") or "")[:4],
        "rating": "%.1f" % rating if rating else "",
        "genres": "، ".join(g["name"] for g in d.get("genres", [])),
        "runtime": d.get("runtime") or 0,
        "seasons": d.get("number_of_seasons") or 0,
        "overview": overview,
        "poster": "https://image.tmdb.org/t/p/w500" + d["poster_path"] if d.get("poster_path") else "",
    }


def main():
    try:
        with open(LIST, encoding="utf-8") as f:
            items = json.load(f)
    except ValueError as e:
        sys.exit("::error file=channels/extract_list.json::ملف القائمة ليس JSON صالحاً: %s" % e)
    try:
        with open(META, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}

    wanted = []
    for item in items:
        if not item.get("tmdb"):
            continue
        kind = "tv" if item.get("type") == "tv" else "movie"
        try:
            wanted.append((kind, int(item["tmdb"])))
        except (TypeError, ValueError):
            print("::warning::رقم tmdb غير صحيح: %r" % item["tmdb"])

    key = os.environ.get("TMDB_API_KEY", "").strip()
    if wanted and not key:
        print("::warning::السر TMDB_API_KEY غير مضاف، فلم تُجلب المعلومات.")
        return

    meta, failed = {}, 0
    for kind, ident in wanted:
        name = "%s:%d" % (kind, ident)
        try:
            meta[name] = describe(key, kind, ident)
        except Exception as e:  # عنصر واحد معطوب لا يوقف البقية
            failed += 1
            print("::warning::تعذّر جلب %s: %s" % (name, e))
            if name in old:
                meta[name] = old[name]

    with open(META, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    print("عناصر بمعلومات: %d، تعذّر: %d" % (len(meta), failed))
    if wanted and failed == len(wanted):
        sys.exit("::error::تعذّر جلب كل العناصر، تحقق من المفتاح والأرقام.")


if __name__ == "__main__":
    main()
