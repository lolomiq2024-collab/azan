from __future__ import annotations

import json
import os
from pathlib import Path

from scripts.sync_episodes import (
    CloudflareRateLimitError,
    EpisodeListingUnavailableError,
    get_new_episodes,
    ordered_seasons,
    previous_season_global_max,
    safe_save,
    scrape_episodes,
)

DATA_FILE = Path("channels/series_list.json")
PREVIEW_FILE = Path("manual_episode_preview.json")


def main() -> None:
    tmdb_id = os.environ.get("TMDB_ID", "").strip()
    if not tmdb_id.isdigit() or int(tmdb_id) <= 0:
        raise SystemExit("خطأ: أدخل TMDB ID رقميًا وصحيحًا.")
    requested_season = os.environ.get("SEASON_NUMBER", "").strip()
    dry_run = os.environ.get("WRITE_CHANGES", "false").strip().lower() not in {
        "1", "true", "yes", "on"
    }

    if not DATA_FILE.exists():
        raise SystemExit(f"لم يُعثر على الملف: {DATA_FILE}")

    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit("قائمة المسلسلات غير صالحة.")

    matches = [
        item for item in data
        if str(item.get("tmdb", "")).strip() == tmdb_id
    ]
    if len(matches) != 1:
        raise SystemExit(
            f"إيقاف آمن: TMDB {tmdb_id} له {len(matches)} سجلًا في القائمة؛ "
            "المطلوب سجل واحد فقط. لم تُعدّل البيانات."
        )

    item = matches[0]
    if item.get("type") != "tv":
        raise SystemExit("إيقاف آمن: رقم TMDB المحدد ليس لمسلسل.")
    series_url = item.get("series_page_url")
    seasons = item.get("seasons")
    if not series_url or not isinstance(seasons, list) or not seasons:
        raise SystemExit("إيقاف آمن: المسلسل لا يحتوي رابط مصدر أو مواسم مسجلة.")

    ordered = ordered_seasons(seasons)
    if requested_season:
        if not requested_season.isdigit():
            raise SystemExit("رقم الموسم يجب أن يكون عددًا صحيحًا.")
        chosen = [
            season for season in ordered
            if str(season.get("season_number", "")) == requested_season
        ]
        if len(chosen) != 1:
            raise SystemExit(f"لم يُعثر على موسم واحد برقم {requested_season}.")
        target_season = chosen[0]
    else:
        target_season = ordered[-1]

    season_num = int(target_season.get("season_number", 1))
    episodes = target_season.setdefault("episodes", [])
    default_duration = (
        episodes[-1].get("duration", "42:00") if episodes else "42:00"
    )
    existing_numbers = {ep.get("episode_number") for ep in episodes}
    existing_urls = {ep.get("page_url") for ep in episodes}
    episode_offset = previous_season_global_max(ordered)

    # استخدام قارئ المصدر الموجود دون تعديل ملفه، مع تمرير TMDB المستهدف فقط.
    scrape_url = (
        series_url if tmdb_id == "336153"
        else (target_season.get("season_page_url") or series_url)
    )
    try:
        scraped = scrape_episodes(
            scrape_url,
            item.get("title", "مسلسل"),
            season_num,
            default_duration,
            series_id=tmdb_id,
            episode_offset=episode_offset,
        )
    except (CloudflareRateLimitError, EpisodeListingUnavailableError) as exc:
        raise SystemExit(f"توقف آمن: {exc}") from exc

    new_items = get_new_episodes(scraped, existing_numbers, existing_urls)
    report = {
        "tmdb_id": tmdb_id,
        "title": item.get("title", ""),
        "season_number": season_num,
        "source_url": scrape_url,
        "existing_episode_count": len(episodes),
        "found_episode_count": len(scraped),
        "new_episode_count": len(new_items),
        "new_episode_numbers": [ep["episode_number"] for ep in new_items],
        "new_episodes": new_items,
        "write_changes": not dry_run,
    }
    PREVIEW_FILE.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if dry_run:
        print("[معاينة فقط] لم يتم تعديل channels/series_list.json.")
        return
    if not new_items:
        print("[لا تغيير] لا توجد حلقات جديدة للحفظ.")
        return

    episodes.extend(new_items)
    episodes.sort(key=lambda ep: int(ep.get("episode_number", 0)))
    safe_save(DATA_FILE, data, len(data))
    print(f"[تم الحفظ] أُضيفت {len(new_items)} حلقة لمسلسل TMDB {tmdb_id} فقط.")


if __name__ == "__main__":
    main()
