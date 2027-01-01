(() => {
  const ID = "__roya_stream_probe__";
  document.getElementById(ID)?.remove();
  const seen = new Map();
  const redact = (raw) => {
    try {
      const u = new URL(raw, location.href);
      if (!/^https?:$/.test(u.protocol)) return null;
      const keys = [...u.searchParams.keys()];
      return {
        url: u.origin + u.pathname + (keys.length ? "?[query values hidden]" : ""),
        host: u.host,
        path: u.pathname,
        query_keys: [...new Set(keys)],
      };
    } catch { return null; }
  };
  const add = (raw, source) => {
    const item = redact(raw);
    if (!item) return;
    if (!/m3u8|mpd|\.mp4|\.m4v|\.ts|\.aac|stream|manifest|playlist|hls|dash|player|video/i.test(item.url)) return;
    const key = item.url + "|" + source;
    seen.set(key, { ...item, source });
  };
  const scan = () => {
    performance.getEntriesByType("resource").forEach(e => add(e.name, "performance"));
    document.querySelectorAll("video,audio,source,iframe").forEach(el => {
      ["src", "currentSrc"].forEach(k => { if (el[k]) add(el[k], el.tagName.toLowerCase() + "." + k); });
    });
    document.querySelectorAll("video").forEach(v => {
      if (v.srcObject) seen.set("media-stream", { source:"video.srcObject", note:"MediaStream object (no URL)" });
    });
    render();
  };
  const panel = document.createElement("div");
  panel.id = ID;
  panel.style.cssText = "position:fixed;z-index:2147483647;inset:12px 8px auto 8px;max-height:75vh;overflow:auto;background:#101820;color:#fff;border:2px solid #38bdf8;border-radius:12px;padding:12px;font:14px/1.45 system-ui;box-shadow:0 4px 24px #0009";
  const heading = document.createElement("div");
  heading.textContent = "تشخيص بث رؤيا — لا يتم إرسال أي بيانات";
  heading.style.cssText = "font-weight:700;margin-bottom:8px";
  const info = document.createElement("div");
  info.style.cssText = "font-size:12px;color:#cbd5e1;margin-bottom:8px";
  const list = document.createElement("pre");
  list.style.cssText = "white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 monospace;background:#0b1118;padding:8px;border-radius:8px";
  const actions = document.createElement("div");
  actions.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:8px";
  const button = (label, fn) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.style.cssText = "border:0;border-radius:8px;padding:9px 12px;background:#0284c7;color:white;font-weight:600";
    b.onclick = fn;
    actions.appendChild(b);
  };
  const report = () => ({
    page: location.origin + location.pathname,
    title: document.title,
    captured_at: new Date().toISOString(),
    note: "Query parameter values, cookies and headers are intentionally excluded.",
    candidates: [...seen.values()],
    video_elements: [...document.querySelectorAll("video")].map(v => ({
      readyState: v.readyState, paused: v.paused, currentTime: Math.round(v.currentTime || 0),
      networkState: v.networkState, hasCurrentSrc: !!v.currentSrc
    })),
    iframe_hosts: [...document.querySelectorAll("iframe")].map(f => { try { return new URL(f.src).host; } catch { return "inline"; } })
  });
  const render = () => {
    const r = report();
    info.textContent = "العناصر المرصودة: " + r.candidates.length + " | عناصر الفيديو: " + r.video_elements.length + " | حدّث الصفحة ثم شغّل البث إن لم تظهر نتائج.";
    list.textContent = r.candidates.length
      ? r.candidates.map((x,i) => (i+1)+". ["+x.source+"] "+x.url+"\n   query keys: "+(x.query_keys||[]).join(", ")).join("\n")
      : "لم يُرصد رابط بث بعد. اترك الصفحة مفتوحة واضغط تشغيل ثم انتظر عدة ثوانٍ.";
  };
  button("تحديث الفحص", scan);
  button("نسخ التقرير", async () => {
    const text = JSON.stringify(report(), null, 2);
    try { await navigator.clipboard.writeText(text); alert("تم نسخ التقرير المنقح. أرسله هنا."); }
    catch { list.textContent = text; alert("تعذر النسخ؛ يمكنك تحديد التقرير ونسخه يدويًا."); }
  });
  button("إغلاق", () => { clearInterval(timer); panel.remove(); });
  panel.append(heading, info, list, actions);
  document.documentElement.appendChild(panel);
  const originalFetch = window.fetch;
  window.fetch = function(...args) { try { add(typeof args[0] === "string" ? args[0] : args[0]?.url, "fetch"); } catch {} return originalFetch.apply(this,args); };
  const originalOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, url, ...rest) { add(url, "xhr"); return originalOpen.call(this,method,url,...rest); };
  scan();
  const timer = setInterval(scan, 2000);
  window.__royaProbeStop = () => { clearInterval(timer); window.fetch = originalFetch; XMLHttpRequest.prototype.open = originalOpen; panel.remove(); };
})();