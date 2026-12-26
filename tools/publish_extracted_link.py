#!/usr/bin/env python3
"""Safely merge one on-demand Worker extraction into channels/extracted_links.json."""

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlparse


def load_json(path, fallback):
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    return value if value is not None else fallback


def collect_tasks(movies, series):
    tasks = []
    for movie in movies if isinstance(movies, list) else []:
        tmdb = str(movie.get("tmdb", "")).strip()
        page_url = str(movie.get("url") or movie.get("page_url") or "").strip()
        if tmdb and page_url:
            tasks.append({
                "key": f"movie_{tmdb}",
                "type": "movie",
                "tmdb": int(tmdb) if tmdb.isdigit() else tmdb,
                "title": movie.get("title", ""),
                "page_url": page_url,
            })
    for item in series if isinstance(series, list) else []:
        tmdb = str(item.get("tmdb", "")).strip()
        if not tmdb:
            continue
        for season in item.get("seasons") or []:
            season_number = season.get("season_number", 1)
            for episode in season.get("episodes") or []:
                episode_number = episode.get("episode_number")
                page_url = str(episode.get("page_url") or episode.get("url") or "").strip()
                if episode_number is None or not page_url:
                    continue
                tasks.append({
                    "key": f"tv_{tmdb}_s{season_number}_e{episode_number}",
                    "type": "tv",
                    "tmdb": int(tmdb) if tmdb.isdigit() else tmdb,
                    "series_id": str(item.get("series_id", "")),
                    "series_title": item.get("title", ""),
                    "season": season_number,
                    "episode": episode_number,
                    "title": episode.get("title", f"{item.get('title', '')} S{season_number}E{episode_number}"),
                    "page_url": page_url,
                })
    return tasks


def valid_http_url(value):
    try:
        parsed = urlparse(str(value or ""))
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def main():
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not event_path:
        raise ValueError("GITHUB_EVENT_PATH is missing")
    event = load_json(event_path, {})
    payload = event.get("client_payload") or {}
    page_url = str(payload.get("page_url") or "").strip()
    direct_url = str(payload.get("direct_url") or "").strip()
    referer = str(payload.get("referer") or "").strip()
    if not valid_http_url(page_url) or not valid_http_url(direct_url):
        raise ValueError("Invalid page_url or direct_url in dispatch payload")
    if referer and not valid_http_url(referer):
        raise ValueError("Invalid referer in dispatch payload")

    tasks = collect_tasks(
        load_json("channels/extract_list.json", []),
        load_json("channels/series_list.json", []),
    )
    matches = [task for task in tasks if task["page_url"] == page_url]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one known episode/movie page; found {len(matches)}")
    task = matches[0]

    path = "channels/extracted_links.json"
    root = load_json(path, {})
    if not isinstance(root, dict):
        raise ValueError("links.json root must be an object")
    items = root.get("items")
    if not isinstance(items, dict):
        raise ValueError("links.json items must be an object")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = dict(task)
    entry.update({
        "direct_url": direct_url,
        "format": str(payload.get("format") or "mp4"),
        "referer": referer or page_url,
        "extractor": "http-worker",
        "updated_at": now,
    })
    expires_at = payload.get("expires_at")
    ttl_seconds = payload.get("ttl_seconds")
    try:
        expires_at = int(expires_at or 0)
    except (TypeError, ValueError):
        expires_at = 0
    try:
        ttl_seconds = max(0, int(ttl_seconds or 0))
    except (TypeError, ValueError):
        ttl_seconds = 0
    if expires_at > 0:
        entry["expires_at"] = expires_at
    if ttl_seconds > 0:
        entry["ttl_seconds"] = ttl_seconds

    old = items.get(task["key"])
    if isinstance(old, dict) and old.get("direct_url") == direct_url and old.get("referer", "") == entry["referer"]:
        print(f"UNCHANGED {task['key']}: the same extracted link is already published")
        return

    items[task["key"]] = entry
    root["updated_at"] = now
    root["total"] = len(items)

    directory = os.path.dirname(path)
    fd, temp_path = tempfile.mkstemp(prefix=".links-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(root, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)

    print(f"PUBLISHED {task['key']} into {path}; total={len(items)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ON_DEMAND_PUBLISH_FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
