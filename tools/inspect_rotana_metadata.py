"""Inspect public Rotana player metadata responses; redact credential-like fields."""
import json,re,urllib.request
from pathlib import Path
URLS=[
 "https://rotana.net/api/channel/439/ar",
 "https://embed.hibridstreaming.com/livestreams/bc104d91-69a0-438b-9332-2ee2ca13ec96",
 "https://embed.hibridstreaming.com/player/48444500-a7d3-4928-86f0-759a5a8c5192/rotana.net",
]
H={"User-Agent":"Mozilla/5.0 Chrome/120 Safari/537.36","Referer":"https://rotana.net/","Origin":"https://rotana.net"}
def clean(x,k=""):
 if re.search(r"(token|secret|auth|signature|cookie|password|jwt|api.?key)",k,re.I): return "[REDACTED]"
 if isinstance(x,dict): return {a:clean(b,a) for a,b in x.items()}
 if isinstance(x,list): return [clean(v,k) for v in x[:30]]
 if isinstance(x,str):
  if x.startswith(("http://","https://")):
   x=re.sub(r"([?&](?:token|sig|key|auth|expires)=[^&]*)",r"\1[REDACTED]",x,flags=re.I)
  return x[:1000]
 return x
out=[]
for url in URLS:
 row={"endpoint":url.split("?")[0]}
 try:
  req=urllib.request.Request(url,headers=H)
  with urllib.request.urlopen(req,timeout=7) as r:
   raw=r.read(100000).decode("utf-8","replace")
   row["status"]=r.status
   try: row["json"]=clean(json.loads(raw))
   except Exception: row["body_preview"]=raw[:500]
 except Exception as e: row["error"]=f"{type(e).__name__}: {str(e)[:180]}"
 out.append(row)
Path("rotana_metadata_inspection.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n")
print(json.dumps(out,ensure_ascii=False,indent=2))
