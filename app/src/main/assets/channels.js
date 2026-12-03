(function () {
  "use strict";

  const STORAGE_URL_KEY = "azan_ch_source_url";
  const DEFAULT_SOURCES = [
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/iptv_links.json",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/links.json"
  ];

  const ID_RULES = [
    {
      id: "ip_is",
      fallbackTitle: "قنوات إسلامية",
      keywords: ["إسلام", "اسلام", "قرآن", "قران", "ديني", "سنة", "مكة", "المدينة", "islamic", "quran", "sunnah"]
    },
    {
      id: "ip_spt",
      fallbackTitle: "القنوات الرياضية",
      keywords: ["رياض", "كرة", "ملاعب", "sport", "sports", "bein", "ssc", "alkass", "football"]
    },
    {
      id: "ip_kid",
      fallbackTitle: "قنوات الأطفال",
      keywords: ["أطفال", "اطفال", "كرتون", "صغار", "kids", "cartoon", "children", "baby"]
    },
    {
      id: "ip_ar",
      fallbackTitle: "القنوات العربية",
      keywords: ["عرب", "أخبار", "اخبار", "دراما", "عامة", "arabic", "news", "jordan", "syria", "lebanon", "egypt"]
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

  function fetchRemoteText(url) {
    return new Promise((resolve) => {
      if (window.HomeBridge && typeof window.HomeBridge.fetchText === "function") {
        const id = nfCounter++;
        nfCallbacks[id] = (txt) => resolve(txt || null);
        window.HomeBridge.fetchText(url, id);
      } else {
        fetch(url)
          .then((r) => (r.ok ? r.text() : null))
          .then((t) => resolve(t))
          .catch(() => resolve(null));
      }
    });
  }

  function parseM3U(content) {
    const lines = content.split(/\r?\n/);
    const channels = [];
    let current = null;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;

      if (line.startsWith("#EXTINF:")) {
        const commaIdx = line.lastIndexOf(",");
        const name = commaIdx !== -1 ? line.slice(commaIdx + 1).trim() : "قناة";
        const groupMatch = line.match(/group-title="([^"]*)"/i);
        current = {
          name: name || "قناة",
          cat: groupMatch && groupMatch[1] ? groupMatch[1].trim() : "القنوات العربية",
          urls: [],
          headers: {}
        };
      } else if (line.startsWith("#EXTVLCOPT:") && current) {
        const opt = line.slice("#EXTVLCOPT:".length).trim();
        const lower = opt.toLowerCase();
        if (lower.startsWith("http-referrer=")) {
          current.headers.Referer = opt.slice("http-referrer=".length).trim();
        } else if (lower.startsWith("http-user-agent=")) {
          current.headers["User-Agent"] = opt.slice("http-user-agent=".length).trim();
        }
      } else if (!line.startsWith("#") && current) {
        current.urls.push(line);
        channels.push(current);
        current = null;
      }
    }
    return channels;
  }

  function normalizeChannels(raw) {
    if (!raw) return [];
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (trimmed.startsWith("#EXTM3U")) {
        return parseM3U(trimmed);
      }
      try {
        raw = JSON.parse(trimmed);
      } catch (_) {
        return [];
      }
    }

    const list = Array.isArray(raw)
      ? raw
      : Array.isArray(raw.channels)
      ? raw.channels
      : raw.items && typeof raw.items === "object"
      ? Object.values(raw.items)
      : [];

    return list
      .map((item, idx) => {
        if (!item) return null;
        const name = item.name || item.title || item.channel_name || `قناة ${idx + 1}`;
        const cat = item.cat || item.category || item.group || "القنوات العربية";
        const headers = {};
        if (item.referer || item.Referer) headers.Referer = item.referer || item.Referer;
        if (item.user_agent || item.userAgent || item["User-Agent"]) {
          headers["User-Agent"] = item.user_agent || item.userAgent || item["User-Agent"];
        }

        let urls = [];
        if (Array.isArray(item.urls)) urls = item.urls.filter(Boolean);
        else if (typeof item.url === "string" && item.url) urls = [item.url];
        else if (typeof item.direct_url === "string" && item.direct_url) urls = [item.direct_url];
        else if (typeof item.page_url === "string" && item.page_url) urls = [item.page_url];

        if (!urls.length) return null;
        return { name, cat, urls, headers };
      })
      .filter(Boolean);
  }

  function resolveTargetRule(rawCat) {
    const clean = String(rawCat || "").toLowerCase().trim();
    for (const rule of ID_RULES) {
      if (rule.keywords.some((kw) => clean.includes(kw.toLowerCase()))) {
        return rule;
      }
    }
    return ID_RULES[3]; // ip_ar افتراضياً
  }

  function findTargetObjectsById(targetId) {
    const found = [];
    const candidates = [window.DS, window.IPTV, window.IP_SEED, window.IP_LAST];

    for (const arr of candidates) {
      if (!Array.isArray(arr)) continue;
      for (const entry of arr) {
        if (!entry || typeof entry !== "object") continue;
        if (entry.id === targetId || entry.k === targetId) {
          found.push(entry);
        }
        if (Array.isArray(entry.items)) {
          for (const sub of entry.items) {
            if (sub && typeof sub === "object" && (sub.id === targetId || sub.k === targetId)) {
              found.push(sub);
            }
          }
        }
      }
    }
    return found;
  }

  function playChannel(ch) {
    if (!ch || !ch.urls || !ch.urls.length) return;
    window.__lastChannelHeaders = ch.headers || {};
    window.__lastChannelPayload = JSON.stringify({
      title: ch.name,
      urls: ch.urls,
      headers: ch.headers || {}
    });
    if (window.HomeBridge && typeof window.HomeBridge.playLive === "function") {
      window.HomeBridge.playLive(ch.name, JSON.stringify(ch.urls));
    }
  }

  function refreshUI() {
    const fns = ["chPaint", "renderLive", "drawLive", "paintCards", "renderCards"];
    for (const name of fns) {
      if (typeof window[name] === "function") {
        try {
          window[name]();
        } catch (_) {}
      }
    }
  }

  function injectChannels(channels) {
    if (!Array.isArray(channels) || !channels.length) return;

    let addedAny = false;

    channels.forEach((ch, idx) => {
      const rule = resolveTargetRule(ch.cat);
      const targets = findTargetObjectsById(rule.id);

      targets.forEach((targetObj) => {
        if (!Array.isArray(targetObj.items)) {
          targetObj.items = [];
        }
        const title = ch.name;
        const exists = targetObj.items.some(
          (it) => it && ((typeof it === "string" && it === title) || it.t === title || it.name === title)
        );
        if (!exists) {
          targetObj.items.push({
            id: rule.id + "_ext_" + idx + "_" + title,
            t: title,
            u: ch.urls,
            live: 1,
            f: function () {
              playChannel(ch);
            }
          });
          addedAny = true;
        }
      });
    });

    if (addedAny) {
      refreshUI();
    }
  }

  async function loadChannels() {
    const customUrl = (localStorage.getItem(STORAGE_URL_KEY) || "").trim();
    const sources = customUrl ? [customUrl, ...DEFAULT_SOURCES] : DEFAULT_SOURCES;

    for (const src of sources) {
      const txt = await fetchRemoteText(src);
      const parsed = normalizeChannels(txt);
      if (parsed.length) {
        injectChannels(parsed);
        return;
      }
    }

    if (window.HomeBridge && typeof window.HomeBridge.loadLinks === "function") {
      window.__links = function (_id, linksJson) {
        const parsed = normalizeChannels(linksJson);
        if (parsed.length) {
          injectChannels(parsed);
        }
      };
      window.HomeBridge.loadLinks(1);
    }
  }

  function init() {
    const tryInject = () => {
      const hasTargets =
        findTargetObjectsById("ip_is").length > 0 ||
        findTargetObjectsById("ip_ar").length > 0 ||
        findTargetObjectsById("ip_spt").length > 0 ||
        findTargetObjectsById("ip_kid").length > 0;

      if (hasTargets) {
        loadChannels();
      } else {
        setTimeout(tryInject, 300);
      }
    };
    tryInject();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
