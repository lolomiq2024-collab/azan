from __future__ import annotations

from collections import Counter
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import requests

URL = "https://www.q-ask.video/series/%D9%85%D8%B3%D9%84%D8%B3%D9%84-%D8%A7%D9%84%D9%85%D8%AA%D8%AF%D8%B1%D8%A8/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
}

def main() -> None:
    print("[تشخيص موجّه] طلب واحد فقط لصفحة مسلسل المتدرب؛ لا تُفتح روابط الحلقات.")
    response = requests.get(URL, headers=HEADERS, timeout=25)
    print(f"HTTP: {response.status_code}")
    if response.status_code in (403, 429):
        print("توقف آمن: رفض الموقع الطلب أو فرض تحديد المعدل. لا إعادة للمحاولة.")
        return
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")

    print(f"Final URL: {response.url}")
    print(f"Page title: {soup.title.get_text(' ', strip=True) if soup.title else '(none)'}")
    print(f"HTML bytes: {len(response.content)}")

    season_nodes = soup.select("[data-season], [class*='season'], [id*='season']")
    print(f"Season-like nodes: {len(season_nodes)}")
    for node in season_nodes[:30]:
        classes = " ".join(node.get("class", []))
        ident = node.get("id", "")
        data_season = node.get("data-season", "")
        label = node.get_text(" ", strip=True)[:120]
        print(f"SEASON_NODE tag={node.name} id={ident!r} class={classes!r} data-season={data_season!r} text={label!r}")

    class_counts = Counter(
        cls for node in soup.find_all(True)
        for cls in (node.get("class") or [])
        if any(token in cls.lower() for token in ("episode", "season", "accordion", "tab", "server"))
    )
    print("Relevant class names:")
    for name, count in class_counts.most_common(50):
        print(f"  {name}: {count}")

    print("Episode/season-like anchors (no links are opened):")
    shown = 0
    for anchor in soup.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True)
        href = anchor.get("href", "").strip()
        combined = f"{label} {href}".lower()
        if not any(word in combined for word in ("حلقة", "الحلقة", "episode", "season", "الموسم", "المتدرب")):
            continue
        absolute = urljoin(response.url, href)
        parsed = urlparse(absolute)
        print(f"  text={label[:100]!r} href={parsed.path[:180]!r}")
        shown += 1
        if shown >= 80:
            break
    print(f"Anchors shown: {shown}")
    print("[انتهى التشخيص] لم يتم تعديل أي ملف أو بيانات حلقات.")

if __name__ == "__main__":
    main()
