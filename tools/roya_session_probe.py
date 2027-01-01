#!/usr/bin/env python3
"""Isolated diagnostic for Roya TV live page; does not edit app/channel data."""
# Diagnostic-only: triggered separately from the Rotana workflow.
import json, re
from urllib.parse import urlsplit, parse_qsl
from playwright.sync_api import sync_playwright

TARGET = "https://roya.tv/live-stream?lang=ar"
PLAYLIST_CANDIDATES = {
    "current_kwikmotion": "https://live.kwikmotion.com/royatvpublic/royatv.smil/playlist.m3u8",
    "community_daioncdn_candidate": "https://royatv-live.daioncdn.net/royatv/royatv.m3u8",
}
UA = ("Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")
MEDIA = re.compile(r"\.(m3u8|mpd|mp4|m4v|ts|aac)(?:$|[?#])", re.I)
captured, events, errors = {}, [], []

def safe_url(url):
    p = urlsplit(url)
    return {"origin_path": f"{p.scheme}://{p.netloc}{p.path}",
            "query_parameter_count": len(parse_qsl(p.query, keep_blank_values=True))}

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=UA, service_workers="allow",
                                      viewport={"width": 1365, "height": 900})
        page = context.new_page()
        def on_request(req):
            if MEDIA.search(req.url) or req.resource_type in ("xhr", "fetch", "document"):
                try: h = req.all_headers()
                except Exception: h = {}
                if len(events) < 160:
                    events.append({"event":"request","url":safe_url(req.url),
                                   "resource_type":req.resource_type,
                                   "has_referer":bool(h.get("referer")),
                                   "has_origin":bool(h.get("origin")),
                                   "has_cookie":bool(h.get("cookie"))})
                if ".m3u8" in urlsplit(req.url).path.lower() and "url" not in captured:
                    captured.update(url=req.url, headers=h, resource_type=req.resource_type)
        def on_response(resp):
            if MEDIA.search(resp.url) or "mpegurl" in resp.headers.get("content-type","").lower() or resp.request.resource_type in ("xhr", "fetch"):
                if len(events) < 160:
                    events.append({"event":"response","url":safe_url(resp.url),
                                   "resource_type":resp.request.resource_type,
                                   "status":resp.status,
                                   "content_type":resp.headers.get("content-type","")})
        context.on("request",on_request); context.on("response",on_response)
        page.on("pageerror",lambda e: errors.append(str(e)[:240]))
        try:
            page.goto(TARGET,wait_until="domcontentloaded",timeout=45000)
            page.wait_for_timeout(12000)
            for frame in list(page.frames):
                for selector in [".jw-icon-display",".vjs-big-play-button",
                                 ".plyr__control--overlaid",'button[aria-label*="play" i]']:
                    try: frame.locator(selector).first.click(timeout=1000,force=True); break
                    except Exception: pass
                try:
                    frame.evaluate("""() => document.querySelectorAll('video').forEach(v => {
                      v.muted=true; const p=v.play(); if(p) p.catch(()=>{});
                    })""")
                except Exception: pass
            page.wait_for_timeout(18000)
            videos=page.evaluate("""() => [...document.querySelectorAll('video')].map(v=>({
              has_current_src:!!v.currentSrc, readyState:v.readyState, paused:v.paused,
              currentTime:v.currentTime, networkState:v.networkState,
              errorCode:v.error?v.error.code:null
            }))""")
            page_state=page.evaluate("""() => ({
              title:document.title,
              readyState:document.readyState,
              iframe_count:document.querySelectorAll('iframe').length,
              iframe_hosts:[...document.querySelectorAll('iframe')].map(x=>{try{return new URL(x.src).host}catch(e){return 'inline'}}),
              video_count:document.querySelectorAll('video').length,
              script_hosts:[...new Set([...document.scripts].map(x=>{try{return new URL(x.src).host}catch(e){return ''}}).filter(Boolean))].slice(0,30),
              body_text:(document.body?.innerText||'').slice(0,500)
            })""")
            results=[]
            # Test the exact playlist already configured for Roya in channels/live.m3u.
            for candidate, playlist_url in PLAYLIST_CANDIDATES.items():
                for mode, headers in [("minimal", {"User-Agent": UA, "Accept": "*/*"}),
                                      ("referer_origin", {"User-Agent": UA, "Accept": "*/*", "Referer": "https://roya.tv/live-stream", "Origin": "https://roya.tv"})]:
                    name = candidate + "_" + mode
                    try:
                        r=context.request.get(playlist_url, headers=headers, timeout=20000)
                        body=r.body()[:65536].decode("utf-8","replace")
                        results.append({"case":name,"url":safe_url(playlist_url),"status":r.status,"content_type":r.headers.get("content-type",""),
                          "bytes_read":len(body),"looks_like_hls":"#EXTM3U" in body,
                          "has_variant":"#EXT-X-STREAM-INF" in body,"has_segments":"#EXTINF" in body,
                          "server":r.headers.get("server",""),
                          "body_preview":re.sub(r"(?i)(token|key|auth|signature)=([^&\\s\\\"]+)",r"\\1=[redacted]",re.sub(r"\\s+"," ",body[:320]))})
                    except Exception as e: results.append({"case":name,"url":safe_url(playlist_url),"error":type(e).__name__+": "+str(e)[:180]})
            if captured.get("url"):
                h=captured["headers"]
                base={"User-Agent":h.get("user-agent",UA),"Accept":h.get("accept","*/*")}
                ref=h.get("referer","https://roya.tv/live-stream")
                org=h.get("origin","https://roya.tv")
                copied={k:v for k,v in h.items() if k.lower() in
                        ("referer","origin","user-agent","accept","accept-language",
                         "sec-fetch-dest","sec-fetch-mode","sec-fetch-site")}
                for name,headers in [
                    ("minimal",base),("referer_origin",{**base,"Referer":ref,"Origin":org}),
                    ("captured_browser_headers",copied)]:
                    try:
                        r=context.request.get(captured["url"],headers=headers,timeout=20000)
                        body=r.body()[:65536].decode("utf-8","replace")
                        results.append({"case":name,"status":r.status,
                          "content_type":r.headers.get("content-type",""),
                          "bytes_read":len(body),"looks_like_hls":"#EXTM3U" in body,
                          "has_variant":"#EXT-X-STREAM-INF" in body,
                          "has_segments":"#EXTINF" in body,
                          "server":r.headers.get("server","")})
                    except Exception as e: results.append({"case":name,"error":type(e).__name__+": "+str(e)[:180]})
            print(json.dumps({"target":TARGET,"playlist_candidates":{k:safe_url(v) for k,v in PLAYLIST_CANDIDATES.items()},
              "captured_hls_request":bool(captured.get("url")),
              "request":({**safe_url(captured["url"]),"resource_type":captured.get("resource_type"),
                         "has_referer":bool(captured["headers"].get("referer")),
                         "has_origin":bool(captured["headers"].get("origin")),
                         "has_cookie":bool(captured["headers"].get("cookie"))}
                         if captured.get("url") else None),
              "network_events":events[:160],"http_checks":results,"videos":videos,
              "page_state":page_state,"page_errors":errors[:8],
              "note":"Query values and cookies are never included."},
              ensure_ascii=False,indent=2))
        finally:
            context.close(); browser.close()
if __name__=="__main__": main()
