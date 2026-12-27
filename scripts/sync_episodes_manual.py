from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# عند تشغيل الملف مباشرةً، أضف جذر المستودع كي تُحلّ حزمة scripts بشكل صحيح.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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
    series_url_input = os.environ.get("SERIES_URL", "").strip()
    series_title_input = os.environ.get("SERIES_TITLE", "").strip()
    dry_run = os.environ.get("WRITE_CHANGES", "false").strip().lower() not in {
        "1", "true", "yes", "on"
    }

    if not DATA_FILE.exists():
        raise SystemExit(f"لم يُعثر على الملف: {DATA_FILE}")

    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit("قائمة المسلسلات غير صالحة.")
    original_count = len(data)

    matches = [
        item for item in data
        if str(item.get("tmdb", "")).strip() == tmdb_id
    ]
    if len(matches) > 1:
        raise SystemExit(
            f"إيقاف آمن: TMDB {tmdb_id} له أكثر من سجل في القائمة؛ "
            "لم تُعدّل البيانات."
        )

    is_new_series = len(matches) == 0
    if is_new_series:
        if not series_url_input or not series_title_input:
            raise SystemExit(
                "المسلسل غير مسجل بعد. أرسل SERIES_URL وSERIES_TITLE مع رقم TMDB."
            )
        item = {
            "series_id": tmdb_id,
            "title": series_title_input,
            "tmdb": int(tmdb_id),
            "type": "tv",
            "series_page_url": series_url_input,
            "seasons": [{"season_number": 1, "episodes": []}],
        }
    else:
        item = matches[0]
        if item.get("type") != "tv":
            raise SystemExit("إيقاف آمن: رقم TMDB المحدد ليس لمسلسل.")
        if series_url_input:
            item["series_page_url"] = series_url_input
        if series_title_input:
            item["title"] = series_title_input

    series_url = item.get("series_page_url")
    seasons = item.get("seasons")
    if not series_url:
        raise SystemExit("أدخل رابط صفحة المسلسل.")
    if not isinstance(seasons, list):
        seasons = []
        item["seasons"] = seasons
    if not seasons:
        seasons.append({"season_number": 1, "episodes": []})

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
    target_index = ordered.index(target_season)
    episodes = target_season.setdefault("episodes", [])
    default_duration = (
        episodes[-1].get("duration", "42:00") if episodes else "42:00"
    )
    existing_numbers = {ep.get("episode_number") for ep in episodes}
    existing_urls = {ep.get("page_url") for ep in episodes}
    # احسب الإزاحة من المواسم السابقة للموسم المختار فقط.
    episode_offset = previous_season_global_max(ordered[:target_index + 1])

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
        "is_new_series": is_new_series,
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
    if not new_items and not is_new_series:
        print("[لا تغيير] لا توجد حلقات جديدة للحفظ.")
        return

    episodes.extend(new_items)
    episodes.sort(key=lambda ep: int(ep.get("episode_number", 0)))
    if is_new_series:
        data.append(item)
    safe_save(DATA_FILE, data, original_count)
    print(
        f"[تم الحفظ] {'أُضيف المسلسل' if is_new_series else 'حُدّث المسلسل'} "
        f"TMDB {tmdb_id} مع {len(new_items)} حلقة جديدة."
    )


if __name__ == "__main__":
    main()
