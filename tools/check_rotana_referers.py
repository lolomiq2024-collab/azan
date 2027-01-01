import json,urllib.request
from pathlib import Path
URL="https://rotana.hibridcdn.net/rotananet/cinemamasr_net-7Y83PP5adWixDF93/playlist.m3u8"
REFERERS=[
 "https://rotana.net/",
 "https://rotana.net/ar/channels?tz=-180#/live/rotana-cinemamasr",
 "https://rotana.net/ar/channels",
]
out=[]
for ref in REFERERS:
 headers={"User-Agent":"Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
          "Referer":ref,"Origin":"https://rotana.net","Accept":"application/vnd.apple.mpegurl,application/x-mpegURL,*/*"}
 try:
  req=urllib.request.Request(URL,headers=headers)
  with urllib.request.urlopen(req,timeout=7) as r:
   b=r.read(2000)
   out.append({"referer":ref,"status":r.status,"content_type":r.headers.get("Content-Type"),"is_hls":b.startswith(b"#EXTM3U")})
 except Exception as e:
  out.append({"referer":ref,"error":f"{type(e).__name__}: {str(e)[:160]}"})
Path("rotana_referer_check.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n")
print(json.dumps(out,ensure_ascii=False,indent=2))
