(function () {
  "use strict";

  const STORAGE_URL_KEY = "azan_ch_source_url";
  const DEFAULT_SOURCES = [
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/iptv_links.json",
    "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/links.json"
  ];

  let allChannels = [];
  let activeCategory = "الكل";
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
      const rawName = commaIdx !== -1 ? line.slice(commaIdx + 1).trim() : "";
      const name = rawName ? `${rawName} (Live)` : "Live Channel";
      const groupMatch = line.match(/group-title="([^"]*)"/i);
      current = {
        name: name,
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
        const cat = item.cat || item.category || item.group || "منوعة";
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

  function renderGrid() {
    const grid = document.getElementById("ch-grid");
    if (!grid) return;

    const filtered =
      activeCategory === "الكل"
        ? allChannels
        : allChannels.filter((c) => c.cat === activeCategory);

    grid.innerHTML = "";

    if (!filtered.length) {
      grid.innerHTML = `<div style="grid-column:1/-1;opacity:.8;padding:20px;">لا توجد قنوات متاحة حالياً. يمكنك ضبط رابط المصدر من الإعدادات.</div>`;
      return;
    }

    filtered.forEach((ch) => {
      const card = document.createElement("div");
      card.className = "ch-card";
      card.tabIndex = 0;

      const nameEl = document.createElement("div");
      nameEl.className = "ch-name";
      nameEl.textContent = ch.name;

      const catEl = document.createElement("div");
      catEl.className = "ch-cat";
      catEl.textContent = ch.cat;

      card.appendChild(nameEl);
      card.appendChild(catEl);

      const launch = () => playChannel(ch);
      card.addEventListener("click", launch);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.keyCode === 13) {
          e.preventDefault();
          launch();
        }
      });

      grid.appendChild(card);
    });
  }

  function playChannel(ch) {
    if (!ch || !ch.urls || !ch.urls.length) return;
    const payload = JSON.stringify({
      title: ch.name,
      urls: ch.urls,
      headers: ch.headers || {}
    });

    if (window.HomeBridge && typeof window.HomeBridge.playLive === "function") {
      window.HomeBridge.playLive(ch.name, JSON.stringify(ch.urls));
      window.__lastChannelHeaders = ch.headers || {};
      window.__lastChannelPayload = payload;
    }
  }

  async function loadChannels() {
    const customUrl = (localStorage.getItem(STORAGE_URL_KEY) || "").trim();
    const sources = customUrl ? [customUrl, ...DEFAULT_SOURCES] : DEFAULT_SOURCES;

    for (const src of sources) {
      const txt = await fetchRemoteText(src);
      const parsed = normalizeChannels(txt);
      if (parsed.length) {
        allChannels = parsed;
        renderGrid();
        return;
      }
    }

    if (window.HomeBridge && typeof window.HomeBridge.loadLinks === "function") {
      window.__links = function (_id, linksJson) {
        const parsed = normalizeChannels(linksJson);
        if (parsed.length) {
          allChannels = parsed;
          renderGrid();
        }
      };
      window.HomeBridge.loadLinks(1);
    } else {
      renderGrid();
    }
  }

  function bindSettingsCard() {
    const cfgBtn = document.getElementById("ch-cfg-btn");
    const cfgCard = document.getElementById("ch-cfg-card");
    const urlInput = document.getElementById("ch-url-input");

    if (urlInput) {
      urlInput.value = localStorage.getItem(STORAGE_URL_KEY) || "";
      const saveUrl = () => {
        const val = urlInput.value.trim();
        if (val) localStorage.setItem(STORAGE_URL_KEY, val);
        else localStorage.removeItem(STORAGE_URL_KEY);
        loadChannels();
      };
      urlInput.addEventListener("change", saveUrl);
      urlInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.keyCode === 13) {
          e.preventDefault();
          saveUrl();
          if (cfgCard) cfgCard.style.display = "none";
        }
      });
    }

    if (cfgBtn && cfgCard) {
      cfgBtn.addEventListener("click", () => {
        const isHidden =
          getComputedStyle(cfgCard).display === "none" || cfgCard.style.display === "none";
        cfgCard.style.display = isHidden ? "block" : "none";
        if (isHidden && urlInput) urlInput.focus();
      });
    }
  }

  function init() {
    bindSettingsCard();
    loadChannels();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

