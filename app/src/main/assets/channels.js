(function () {
  "use strict";

  const STORAGE_URL_KEY = "azan_ch_source_url";
  const DEFAULT_SOURCES = [
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/iptv_links.json",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/links.json"
  ];

  const CATEGORY_RULES = [
    {
      target: "قنوات إسلامية",
      keywords: ["إسلام", "اسلام", "قرآن", "قران", "ديني", "سنة", "مكة", "المدينة", "islamic", "quran"]
    },
    {
      target: "القنوات العربية",
      keywords: ["عرب", "أخبار", "اخبار", "دراما", "عامة", "arabic", "news"]
    },
    {
      target: "القنوات الرياضية",
      keywords: ["رياض", "كرة", "ملاعب", "sport", "sports", "bein", "ssc", "alkass"]
    },
    {
      target: "قنوات الأطفال",
      keywords: ["أطفال", "اطفال", "كرتون", "صغار", "kids", "cartoon", "children"]
    }
  ];

  let nfCounter = 1;
  const nfCallbacks = Object.create(null);
  const channelMetaByTitle = Object.create(null);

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

  function matchSectionTitle(rawCat) {
    const clean = String(rawCat || "").toLowerCase().trim();
    for (const rule of CATEGORY_RULES) {
      if (rule.keywords.some((kw) => clean.includes(kw.toLowerCase()))) {
        return rule.target;
      }
    }
    return rawCat && String(rawCat).trim() ? String(rawCat).trim() : "القنوات العربية";
  }

  function findOrCreateSection(sectionTitle) {
    if (!Array.isArray(window.DS)) return null;
    let sec = window.DS.find((d) => d && String(d.t || "").trim() === sectionTitle);
    if (!sec) {
      sec = window.DS.find(
        (d) => d && String(d.t || "").toLowerCase().includes(sectionTitle.toLowerCase())
      );
    }
    if (!sec) {
      sec = {
        id: "cat_" + sectionTitle.replace(/\s+/g, "_"),
        t: sectionTitle,
        live: true,
        items: []
      };
      window.DS.push(sec);
    }
    if (!Array.isArray(sec.items)) sec.items = [];
    return sec;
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

  function injectIntoSections(channels) {
    if (!Array.isArray(window.DS) || !channels.length) return;

    channels.forEach((ch, idx) => {
      const secTitle = matchSectionTitle(ch.cat);
      const sec = findOrCreateSection(secTitle);
      if (!sec) return;

      channelMetaByTitle[ch.name] = ch;

      const existingIdx = sec.items.findIndex((it) => it && it.t === ch.name);
      const itemObj = {
        id: "ext_ch_" + idx + "_" + ch.name,
        t: ch.name,
        u: ch.urls,
        live: true,
        f: function () {
          playChannel(ch);
        }
      };

      if (existingIdx >= 0) {
        sec.items[existingIdx] = Object.assign({}, sec.items[existingIdx], itemObj);
      } else {
        sec.items.push(itemObj);
      }
    });

    if (typeof window.chPaint === "function") {
      try {
        window.chPaint();
      } catch (_) {}
    }
  }

  async function loadChannels() {
    const customUrl = (localStorage.getItem(STORAGE_URL_KEY) || "").trim();
    const sources = customUrl ? [customUrl, ...DEFAULT_SOURCES] : DEFAULT_SOURCES;

    for (const src of sources) {
      const txt = await fetchRemoteText(src);
      const parsed = normalizeChannels(txt);
      if (parsed.length) {
        injectIntoSections(parsed);
        return;
      }
    }

    if (window.HomeBridge && typeof window.HomeBridge.loadLinks === "function") {
      window.__links = function (_id, linksJson) {
        const parsed = normalizeChannels(linksJson);
        if (parsed.length) {
          injectIntoSections(parsed);
        }
      };
      window.HomeBridge.loadLinks(1);
    }
  }

  function init() {
    const tryInject = () => {
      if (Array.isArray(window.DS)) {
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
