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

  const CAT_GROUPS = [
    {
      idx: 0,
      label: "Islamic",
      keywords: [
        "إسلام", "اسلام", "قرآن", "قران", "ديني", "سنة", "سنه",
        "تفسير", "دعوة", "مكة", "المدينة", "رسالة", "الرسالة",
        "islamic", "quran", "sunnah", "makkah", "madinah", "risala"
      ]
    },
    {
      idx: 2,
      label: "Sports",
      keywords: [
        "رياض", "كرة", "ملاعب", "sport", "sports",
        "bein", "ssc", "alkass", "football", "soccer"
      ]
    },
    {
      idx: 3,
      label: "Kids",
      keywords: [
        "أطفال", "اطفال", "كرتون", "صغار", "kids",
        "cartoon", "children", "baby", "spacetoon", "mbc3"
      ]
    },
    {
      idx: 1,
      label: "Arabic",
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

  function detectCategory(groupTitle, channelName) {
    const text = `${groupTitle || ""} ${channelName || ""}`.toLowerCase();
    for (const rule of CAT_GROUPS) {
      if (rule.keywords.some((kw) => text.includes(kw.toLowerCase()))) {
        return rule;
      }
    }
    return CAT_GROUPS[3]; // Arabic (1)
  }

  function normalizeM3UForOwnParse(m3uText) {
    const lines = fixMojibake(String(m3uText || "")).split(/\r?\n/);
    const out = ["#EXTM3U"];
    let curTitle = "";
    let curGroup = "Arabic";
    let curOpts = [];

    function flushUrl(urlLine) {
      if (!curTitle || !/^https?:\/\//i.test(urlLine)) return;
      const safeGroup = curGroup.replace(/"/g, "");
      const safeTitle = curTitle.replace(/[\r\n]+/g, " ").trim();
      out.push(`#EXTINF:-1 group-title="${safeGroup}",${safeTitle}`);
      for (let i = 0; i < curOpts.length; i++) {
        out.push(curOpts[i]);
      }
      out.push(urlLine.trim());
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;

      if (line.startsWith("#EXTINF:")) {
        curOpts = [];
        const commaIdx = line.lastIndexOf(",");
        curTitle = commaIdx !== -1 ? fixMojibake(line.slice(commaIdx + 1).trim()) : "";
        const grpMatch = line.match(/group-title="([^"]*)"/i);
        const rawGrp = grpMatch && grpMatch[1] ? fixMojibake(grpMatch[1].trim()) : "";
        const cat = detectCategory(rawGrp, curTitle);
        curGroup = rawGrp || cat.label;
      } else if (line.startsWith("#EXTVLCOPT:")) {
        curOpts.push(line);
      } else if (line.startsWith("#")) {
        if (line.startsWith("# =====")) {
          curTitle = "";
          curOpts = [];
        }
      } else if (/^https?:\/\//i.test(line)) {
        flushUrl(line);
      }
    }

    return out.length > 1 ? out.join("\n") : "";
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

  function forceFullRefresh() {
    try {
      if (typeof window.ipMerge === "function") {
        const baseList = []
          .concat(Array.isArray(window.IP_LAST) ? window.IP_LAST : [])
          .concat(Array.isArray(window.IP_SEED) ? window.IP_SEED : []);
        window.ipMerge(baseList);
      }
    } catch (_) {}

    try {
      if (typeof window.ipRebuild === "function") {
        window.ipRebuild();
      }
    } catch (_) {}

    try {
      if (Array.isArray(window.IP_ALL)) {
        const flatAll = [];
        for (let c = 0; c < window.IP_ALL.length; c++) {
          const items = (window.IP_ALL[c] && window.IP_ALL[c].items) || [];
          for (let j = 0; j < items.length; j++) {
            const it = items[j];
            const urls = Array.isArray(it.u) ? it.u : it.a ? it.a : [];
            if (it.t && urls.length) {
              flatAll.push({
                t: it.t,
                u: urls[0],
                c: c,
                k: it.pk || "",
                r: 50
              });
            }
          }
        }
        if (flatAll.length) {
          localStorage.setItem("iptv_cache8", JSON.stringify(flatAll.slice(0, 2500)));
        }
      }
    } catch (_) {}

    try {
      if (typeof window.ipRefresh === "function") {
        window.ipRefresh();
      }
    } catch (_) {}

    try {
      if (
        window.scr === "duroos" &&
        window.dv === "menu" &&
        typeof window.openDuroos === "function" &&
        (window.DS === window.IPTV ||
          window.DS === window.IPTOP ||
          window.DS === window.IPMOV ||
          window.DS === window.IPSER)
      ) {
        const safeSel = Math.max(0, Math.min(Number(window.dsel) || 0, (window.DS && window.DS.length ? window.DS.length - 1 : 0)));
        window.openDuroos("menu", safeSel, window.DS);
      } else if (typeof window.dPaint === "function") {
        window.dPaint();
      }
    } catch (_) {}
  }

  function applyM3UText(rawText) {
    const normalized = normalizeM3UForOwnParse(rawText);
    if (!normalized) return false;

    try {
      localStorage.setItem("ip_own1", normalized);
    } catch (_) {}

    if (typeof window.ownUse === "function") {
      try {
        window.ownUse(normalized);
      } catch (_) {}
    } else if (typeof window.ownParse === "function") {
      try {
        window.IP_OWN = window.ownParse(normalized);
      } catch (_) {}
    }

    forceFullRefresh();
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

  function init() {
    const waitReady = () => {
      if (typeof window.ipMerge === "function" || typeof window.ownUse === "function") {
        runSync();
        setTimeout(runSync, 1500);
      } else {
        setTimeout(waitReady, 250);
      }
    };
    waitReady();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
