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

  const CAT_KEYWORDS = [
    {
      idx: 0,
      keywords: [
        "إسلام", "اسلام", "قرآن", "قران", "ديني", "سنة", "سنه",
        "تفسير", "دعوة", "مكة", "المدينة", "رسالة", "الرسالة",
        "islamic", "quran", "sunnah", "makkah", "madinah", "risala"
      ]
    },
    {
      idx: 2,
      keywords: [
        "رياض", "كرة", "ملاعب", "sport", "sports",
        "bein", "ssc", "alkass", "football", "soccer"
      ]
    },
    {
      idx: 3,
      keywords: [
        "أطفال", "اطفال", "كرتون", "صغار", "kids",
        "cartoon", "children", "baby", "spacetoon", "mbc3"
      ]
    },
    {
      idx: 1,
      keywords: [
        "عرب", "أخبار", "اخبار", "دراما", "عامة",
        "أردن", "اردن", "سوري", "لبنان", "مصر", "خليج",
        "arabic", "news", "jordan", "syria", "lebanon", "egypt",
        "mbc", "rotana", "al jazeera", "الجزيرة", "العربية", "رؤيا", "المملكة"
      ]
    }
  ];

  let nfCounter = 1;
  const nfCallbacks = Object.create(null);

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

  function detectCategoryIndex(groupTitle, channelName) {
    const text = `${groupTitle || ""} ${channelName || ""}`.toLowerCase();
    for (const rule of CAT_KEYWORDS) {
      if (rule.keywords.some((kw) => text.includes(kw.toLowerCase()))) {
        return rule.idx;
      }
    }
    return 1;
  }

  function parseM3UToOwnItems(m3uText) {
    const lines = fixMojibake(String(m3uText || "")).split(/\r?\n/);
    const items = [];
    let current = null;

    function flush() {
      if (current && current.t && current.u.length) {
        items.push(current);
      }
      current = null;
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;

      if (line.startsWith("#EXTINF:")) {
        flush();
        const commaIdx = line.lastIndexOf(",");
        const title = commaIdx !== -1 ? fixMojibake(line.slice(commaIdx + 1).trim()) : "";
        const grpMatch = line.match(/group-title="([^"]*)"/i);
        const grp = grpMatch && grpMatch[1] ? fixMojibake(grpMatch[1].trim()) : "";
        current = {
          t: title,
          c: detectCategoryIndex(grp, title),
          u: [],
          pk: "",
          _grp: grp,
          _hdr: {}
        };
      } else if (line.startsWith("#EXTVLCOPT:") && current) {
        const opt = line.slice("#EXTVLCOPT:".length).trim();
        const lower = opt.toLowerCase();
        if (lower.startsWith("http-referrer=")) {
          current._hdr.Referer = opt.slice("http-referrer=".length).trim();
        } else if (lower.startsWith("http-user-agent=")) {
          current._hdr["User-Agent"] = opt.slice("http-user-agent=".length).trim();
        }
      } else if (line.startsWith("#")) {
        if (line.startsWith("# =====") && current) {
          flush();
        }
      } else if (current && /^https?:\/\//i.test(line)) {
        const hdrSuffix =
          current._hdr.Referer || current._hdr["User-Agent"]
            ? "|hdr:" + encodeURIComponent(JSON.stringify(current._hdr))
            : "";
        const entryUrl = line + hdrSuffix;
        if (current.u.indexOf(entryUrl) === -1 && current.u.length < 6) {
          current.u.push(entryUrl);
        }
      }
    }

    flush();
    return items;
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

  function forceRefreshAll() {
    try {
      if (typeof window.ipMerge === "function" && Array.isArray(window.IP_LAST) && Array.isArray(window.IP_SEED)) {
        window.ipMerge(window.IP_LAST.concat(window.IP_SEED));
      }
    } catch (_) {}

    const fns = ["ipRefresh", "chPaint", "renderLive", "drawLive", "paintCards", "renderCards"];
    for (const fnName of fns) {
      if (typeof window[fnName] === "function") {
        try {
          window[fnName]();
        } catch (_) {}
      }
    }
  }

  function applyM3UText(rawText) {
    const cleanText = fixMojibake(String(rawText || "")).trim();
    if (!cleanText || cleanText.indexOf("#EXTINF:") === -1) return false;

    try {
      localStorage.setItem("ip_own1", cleanText);
    } catch (_) {}

    const parsedItems = parseM3UToOwnItems(cleanText);
    if (!parsedItems.length) return false;

    if (Array.isArray(window.IP_OWN)) {
      window.IP_OWN = parsedItems;
    }

    if (typeof window.ownUse === "function") {
      try {
        window.ownUse(cleanText);
      } catch (_) {}
    }

    if (Array.isArray(window.IP_OWN) && window.IP_OWN.length === 0) {
      window.IP_OWN = parsedItems;
    }

    forceRefreshAll();
    return true;
  }

  async function runSync() {
    const customUrl = (localStorage.getItem(STORAGE_URL_KEY) || "").trim();
    const sources = customUrl ? [customUrl, ...DEFAULT_LIVE_SOURCES] : DEFAULT_LIVE_SOURCES;

    for (const src of sources) {
      const txt = await fetchSourceText(src);
      if (txt && applyM3UText(txt)) {
        return;
      }
    }

    try {
      const cached = localStorage.getItem("ip_own1");
      if (cached) {
        applyM3UText(cached);
      }
    } catch (_) {}
  }

  function startWatcher() {
    let attempts = 0;
    const timer = setInterval(function () {
      attempts++;
      const ready =
        Array.isArray(window.IP_OWN) &&
        (typeof window.ipRefresh === "function" || typeof window.chPaint === "function");

      if (ready) {
        runSync();
        if (attempts >= 3) {
          clearInterval(timer);
        }
      } else if (attempts >= 25) {
        clearInterval(timer);
      }
    }, 400);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startWatcher);
  } else {
    startWatcher();
  }
})();
