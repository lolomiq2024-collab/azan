"""اختبار سريع لرابط HLS الذي اكتشفه مشغل روتانا JavaScript."""
import json
import re
import urllib.request
from urllib.parse import urljoin
from pathlib import Path

URL = "https://rotana.hibridcdn.net/rotananet/cinemamasr_net-7Y83PP5adWixDF93/playlist.m3u8?=&=&=&=&=1365&=900&=&=&=&=1c549a4e-d93b-c081-81ac-2a73482fd9d7&=idfa"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://rotana.net/",
    "Origin": "https://rotana.net",
}

def get(url, limit=200000):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=8) as response:
        data = response.read(limit)
        return response.status, response.headers.get("Content-Type", ""), data.decode("utf-8", "replace")

result = {"channel":"Rotana Cinema Egypt", "manifest_test":None, "variant_test":None, "segment_test":None}
try:
    status, ctype, body = get(URL)
    is_hls = "#EXTM3U" in body[:500]
    result["manifest_test"] = {"status":status, "content_type":ctype, "is_hls":is_hls,
                              "preview":body[:1200] if is_hls else body[:300]}
    if is_hls:
        lines=[x.strip() for x in body.splitlines() if x.strip()]
        variants=[]
        for i,line in enumerate(lines):
            if line.startswith("#EXT-X-STREAM-INF:") and i+1 < len(lines):
                m=re.search(r"RESOLUTION=\d+x(\d+)",line)
                variants.append({"url":urljoin(URL,lines[i+1]),"height":int(m.group(1)) if m else None})
        if variants:
            eligible=[v for v in variants if v["height"] and v["height"]<=480]
            chosen=max(eligible,key=lambda x:x["height"]) if eligible else variants[-1]
            vs,vc,vb=get(chosen["url"])
            result["variant_test"]={"status":vs,"content_type":vc,"height":chosen["height"],"is_hls":"#EXTM3U" in vb[:500],"preview":vb[:800]}
            child_lines=[x.strip() for x in vb.splitlines() if x.strip() and not x.startswith("#")]
            if "#EXT-X-STREAM-INF:" not in vb and child_lines:
                ss,sc,sb=get(urljoin(chosen["url"],child_lines[0]))
                result["segment_test"]={"status":ss,"content_type":sc,"bytes":len(sb)}
        else:
            segs=[x for x in lines if not x.startswith("#")]
            if segs:
                ss,sc,sb=get(urljoin(URL,segs[0]))
                result["segment_test"]={"status":ss,"content_type":sc,"bytes":len(sb)}
except Exception as e:
    result["error"]=f"{type(e).__name__}: {str(e)[:300]}"
Path("rotana_hls_quickcheck.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
print(json.dumps(result,ensure_ascii=False,indent=2))
