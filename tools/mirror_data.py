"""ينسخ بيانات channels من فرع final (المصدر) إلى الفروع الأخرى التي تقرأ منها نسخ التطبيق."""
import os
import shutil
import subprocess
import tempfile
import time

SOURCE = "final"
LINKS = ["links.json", "links_fast.json"]
TILE_LINKS = [
    "links/series-arabic.json", "links/series-turkish.json", "links/series-kids.json",
    "links/movies-arabic.json", "links/movies-foreign.json", "links/movies-kids.json",
]
TARGETS = {
    # main: كل بيانات VOD وseries
    "main": LINKS + TILE_LINKS + [
        "extract_list.json", "series_list.json", "vod_meta.json",
        "series_meta.json", "vod_sections.json", "series_sections.json",
    ],
    # extractor-player: احتياط قديم بقوائم خاصة به، يُزوَّد بالروابط فقط
    "extractor-player": LINKS + TILE_LINKS,
}
BOT = [
    "-c", "user.name=github-actions[bot]",
    "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
]


def git(*args, cwd=None, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def fetch(branch):
    git("fetch", "--depth=1", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")


def mirror(branch, files):
    fetch(SOURCE)
    fetch(branch)
    tmp = tempfile.mkdtemp()
    try:
        git("worktree", "add", "--detach", tmp, f"origin/{branch}")
        for name in files:
            path = f"channels/{name}"
            if git("cat-file", "-e", f"origin/{SOURCE}:{path}", check=False).returncode == 0:
                git("checkout", f"origin/{SOURCE}", "--", path, cwd=tmp)
        if git("diff", "--cached", "--quiet", cwd=tmp, check=False).returncode == 0:
            print(f"[mirror] {branch}: لا تغيير")
            return
        if os.environ.get("DRY_RUN"):
            print(f"[mirror] {branch} (معاينة):\n{git('diff', '--cached', '--stat', cwd=tmp).stdout}")
            return
        git(*BOT, "commit", "-m", f"Mirror data from {SOURCE} [skip ci]", cwd=tmp)
        git("push", "origin", f"HEAD:{branch}", cwd=tmp)
        print(f"[mirror] {branch}: تم التحديث")
    finally:
        git("worktree", "remove", "--force", tmp, check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    failed = []
    for branch, files in TARGETS.items():
        for attempt in range(1, 4):
            try:
                mirror(branch, files)
                break
            except subprocess.CalledProcessError as exc:
                print(f"[mirror] {branch} فشل (محاولة {attempt}): {exc.stderr.strip()[:200]}")
                time.sleep(attempt * 3)
        else:
            failed.append(branch)
    if failed:
        raise SystemExit(f"تعذر تزويد: {', '.join(failed)}")


if __name__ == "__main__":
    main()
