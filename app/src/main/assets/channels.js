(function () {
  "use strict";

  const STORAGE_URL_KEY = "azan_live_m3u_url";
  const DEFAULT_LIVE_SOURCES = [
    "live.m3u",
    "channels/live.m3u",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/live.m3u",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/Tg/channels/live.m3u",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/Tg-backup/channels/live.m3u"
  ];

  let nfCounter = 1;
  const nfCallbacks = Object.create(null);
  let lastInjectedSignature = "";

  window.__nf = function (id, text) {
    const fn = nfCallbacks[id];
    if (fn) {
      delete nfCallbacks[id];
      fn(text);
    }
  };

  function fixMojibake(str) {
    if (!str || typeof str !== "string") return "";
    if (!/[ØÙÃÂ]/.test(str)) return str;
    try {
      const bytes = new Uint8Array(str.length);
      for (let i = 0; i < str.length; i++) {
        bytes[i] = str.charCodeAt(i) & 0xff;
      }
      const decoded = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
      return decoded && !decoded.includes("\ufffd") ? decoded : str;
    } catch (_) {
      return str;
    }
  }

  function extractHeadersMap(m3uText) {
    const headersByTitle = Object.create(null);
    const lines = fixMojibake(String(m3uText || "")).split(/\r?\n/);
    let currentTitle = "";
    let currentHeaders = {};

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;

      if (line.startsWith("#EXTINF:")) {
        if (currentTitle && Object.keys(currentHeaders).length) {
          headersByTitle[currentTitle] = Object.assign({}, currentHeaders);
        }
        const commaIdx = line.lastIndexOf(",");
        currentTitle = commaIdx !== -1 ? fixMojibake(line.slice(commaIdx + 1).trim()) : "";
        currentHeaders = {};
      } else if (line.startsWith("#EXTVLCOPT:") && currentTitle) {
        const opt = line.slice("#EXTVLCOPT:".length).trim();
        const lower = opt.toLowerCase();
        if (lower.startsWith("http-referrer=")) {
          currentHeaders.Referer = opt.slice("http-referrer=".length).trim();
        } else if (lower.startsWith("http-user-agent=")) {
          currentHeaders["User-Agent"] = opt.slice("http-user-agent=".length).trim();
        }
      }
    }

    if (currentTitle && Object.keys(currentHeaders).length) {
      headersByTitle[currentTitle] = Object.assign({}, currentHeaders);
    }

    return headersByTitle;
  }

  function attachPlayerHeaderHook(m3uText) {
    const headersByTitle = extractHeadersMap(m3uText);
    window.__m3uHeadersByTitle = headersByTitle;

    if (window.HomeBridge && typeof window.HomeBridge.playLive === "function" && !window.HomeBridge.__hdrWrapped) {
      const origPlayLive = window.HomeBridge.playLive.bind(window.HomeBridge);
      window.HomeBridge.playLive = function (title, urlsArg) {
        const cleanTitle = fixMojibake(String(title || ""));
        const hdr = headersByTitle[cleanTitle] || headersByTitle[title] || {};
        window.__lastChannelHeaders = hdr;
        window.__lastChannelPayload = JSON.stringify({
          title: cleanTitle,
          urls: urlsArg,
          headers: hdr
        });
        return origPlayLive(title, urlsArg);
      };
      window.HomeBridge.__hdrWrapped = true;
    }
  }

  function fetchSourceText(url) {
    return new Promise((resolve) => {
      if (/^https?:\/\//i.test(url) && window.HomeBridge && typeof window.HomeBridge.fetchText === "function") {
        const id = nfCounter++;
        nfCallbacks[id] = (txt) => resolve(txt ? fixMojibake(txt) : null);
        window.HomeBridge.fetchText(url, id);
        return;
      }

      try {
        const xhr = new XMLHttpRequest();
        xhr.open("GET", url, true);
        xhr.onreadystatechange = function () {
          if (xhr.readyState === 4) {
            if ((xhr.status === 200 || xhr.status === 0) && xhr.responseText) {
              resolve(fixMojibake(xhr.responseText));
            } else {
              resolve(null);
            }
          }
        };
        xhr.onerror = function () {
          resolve(null);
        };
        xhr.send();
      } catch (_) {
        resolve(null);
      }
    });
  }

  function applyLiveM3UText(rawText) {
    const cleanText = fixMojibake(String(rawText || "")).trim();
    if (!cleanText || cleanText.indexOf("#EXTINF:") === -1) return false;

    const sig = cleanText.length + ":" + cleanText.slice(0, 120);
    if (sig === lastInjectedSignature) return true;

    attachPlayerHeaderHook(cleanText);

    if (typeof window.ownUse === "function") {
      try {
        const ok = window.ownUse(cleanText);
        if (ok) {
          lastInjectedSignature = sig;
          try {
            localStorage.setItem("ip_own1", cleanText);
          } catch (_) {}
          return true;
        }
      } catch (_) {}
    }

    if (typeof window.ownParse === "function" && Array.isArray(window.IP_OWN)) {
      try {
        const parsed = window.ownParse(cleanText);
        if (parsed && parsed.length) {
          window.IP_OWN = parsed;
          if (typeof window.ipMerge === "function" && Array.isArray(window.IP_LAST) && Array.isArray(window.IP_SEED)) {
            window.ipMerge(window.IP_LAST.concat(window.IP_SEED));
          }
          if (typeof window.ipRefresh === "function") {
            window.ipRefresh();
          } else if (typeof window.chPaint === "function") {
            window.chPaint();
          }
          lastInjectedSignature = sig;
          return true;
        }
      } catch (_) {}
    }

    return false;
  }

  async function syncLiveChannels() {
    const customUrl = (localStorage.getItem(STORAGE_URL_KEY) || "").trim();
    const candidates = customUrl ? [customUrl, ...DEFAULT_LIVE_SOURCES] : DEFAULT_LIVE_SOURCES;

    for (const src of candidates) {
      const txt = await fetchSourceText(src);
      if (txt && applyLiveM3UText(txt)) {
        return;
      }
    }

    try {
      const cached = localStorage.getItem("ip_own1");
      if (cached) {
        applyLiveM3UText(cached);
      }
    } catch (_) {}
  }

  function init() {
    const waitForEngine = () => {
      if (typeof window.ownUse === "function" || typeof window.ownParse === "function") {
        syncLiveChannels();
        setTimeout(function () {
          if (typeof window.ipRefresh === "function") {
            try {
              window.ipRefresh();
            } catch (_) {}
          }
        }, 1200);
      } else {
        setTimeout(waitForEngine, 250);
      }
    };
    waitForEngine();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
