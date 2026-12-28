import puppeteer from "@cloudflare/puppeteer";

/**
 * Azan On-Demand HTTP-Only Link Extractor — Cloudflare Worker (Free Tier)
 *
 * غير متعارض تماماً مع GitHub Actions:
 * - لا يكتب إلى GitHub ولا يلمس ملفات channels/links*.json إطلاقاً.
 * - يُستدعى فقط عند الحاجة (عند انتهاء الرابط المحفوظ أو غيابه أو فشل تشغيله).
 * - بدون أي مكتبات خارجية (Zero Dependencies)؛ جاهز للصق في لوحة Cloudflare أو Wrangler.
 */

const USER_AGENT =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

const EXT_LIST = ["m3u8", "mp4", "mpd", "webm", "mkv", "mov", "m3u"];
const EXT_PART = EXT_LIST.join("|");
const VIDEO_RE = new RegExp(
  `https?://[^\\s"'<>\\\\]+?\\.(?:${EXT_PART})(?![A-Za-z0-9])(?:\\?[^\\s"'<>\\\\]*)?`,
  "gi"
);
const SOURCE_SRC_RE = /<source[^>]+src=["']([^"']+)["']/gi;
const MEDIA_HREF_RE = new RegExp(
  `<a[^>]+href=["']([^"']+\\.(?:${EXT_PART})(?:\\?[^"']*)?)["']`,
  "gi"
);
const IFRAME_SRC_RE = /<iframe[^>]+src=["']([^"']+)["']/gi;
const META_REFRESH_RE =
  /<meta[^>]+http-equiv=["']?refresh["']?[^>]+content=["']?\d+\s*;\s*url=([^"'>\s]+)/i;
const PACKER_RE =
  /eval\(function\(p,a,c,k,e,[dr]\)\{[\s\S]*?\}\('((?:\\'|[^'])*)',\s*(\d+),\s*(\d+),\s*'((?:\\'|[^'])*)'\.split\('\|'\)/g;

const BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";

const AD_HOST_FRAGMENTS = [
  "doubleclick",
  "googlesyndication",
  "googletagmanager",
  "google-analytics",
  "cloudflareinsights",
  "facebook.com",
  "twitter.com",
  "x.com",
  "adskeeper",
  "popads",
  "propellerads",
  "histats",
  "yandex",
];

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
};

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body, null, 2), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      ...CORS_HEADERS,
      ...extraHeaders,
    },
  });
}

function cleanText(text) {
  return String(text || "")
    .replace(/\\\//g, "/")
    .replace(/\\u002F/gi, "/")
    .replace(/\\u0026/gi, "&")
    .replace(/&amp;/g, "&");
}

function isDisallowedHost(hostname) {
  const host = String(hostname || "").toLowerCase().replace(/^\[|\]$/g, "");
  if (!host) return true;
  if (host === "localhost" || host.endsWith(".local") || host.endsWith(".internal")) return true;
  if (host === "::1" || host === "0.0.0.0" || host.startsWith("fc") || host.startsWith("fd") || host.startsWith("fe80:")) {
    return true;
  }
  const ipv4 = host.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (ipv4) {
    const a = Number(ipv4[1]);
    const b = Number(ipv4[2]);
    if (a === 10 || a === 127 || a === 0) return true;
    if (a === 169 && b === 254) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
  }
  return false;
}

function normalizeUrl(raw) {
  const cleaned = cleanText(raw).trim().split("#")[0];
  if (!cleaned) return "";
  try {
    const u = new URL(cleaned);
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    if (isDisallowedHost(u.hostname)) return "";
    u.pathname = u.pathname
      .split("/")
      .map((seg) => encodeURIComponent(safeDecode(seg)).replace(/%2C/gi, ",").replace(/%3A/gi, ":").replace(/%40/gi, "@").replace(/%24/gi, "$").replace(/%26/gi, "&").replace(/%2B/gi, "+").replace(/%3B/gi, ";").replace(/%3D/gi, "="))
      .join("/");
    return u.toString();
  } catch {
    return "";
  }
}

function safeDecode(seg) {
  try {
    return decodeURIComponent(seg);
  } catch {
    return seg;
  }
}

function originReferer(rawUrl) {
  try {
    const u = new URL(rawUrl);
    return `${u.protocol}//${u.host}/`;
  } catch {
    return rawUrl;
  }
}

function detectFormat(url) {
  const low = url.toLowerCase();
  for (const ext of EXT_LIST) {
    if (new RegExp(`\\.${ext}(?:[?#&]|$)`).test(low)) return ext;
  }
  return "mp4";
}

function isAdOrJunk(url) {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase();
    const p = parsed.pathname.toLowerCase();
    // Match ad domains against the hostname, not the full URL. Substring
    // matching "x.com" against the full URL incorrectly rejects hosts such
    // as "stream.foupix.com".
    if (AD_HOST_FRAGMENTS.some((fragment) => {
      if (fragment.includes(".")) {
        return host === fragment || host.endsWith("." + fragment);
      }
      return host.includes(fragment);
    })) return true;
    // Plyr's built-in blank asset is a placeholder, not playable content.
    if (host === "cdn.plyr.io" && p === "/static/blank.mp4") return true;
    if (/\.(gif|png|jpg|jpeg|webp|svg|css|js|ico)$/.test(p)) return true;
  } catch {
    return true;
  }
  return false;
}

function baseN(num, base) {
  if (num === 0) return "0";
  let out = "";
  let n = num;
  while (n > 0) {
    out = BASE62[n % base] + out;
    n = Math.floor(n / base);
  }
  return out;
}

function unpackDeanEdwards(html) {
  const results = [];
  PACKER_RE.lastIndex = 0;
  let m;
  while ((m = PACKER_RE.exec(html)) !== null) {
    const payload = m[1].replace(/\\'/g, "'").replace(/\\\\/g, "\\");
    const radix = Number(m[2]);
    const count = Number(m[3]);
    const symtab = m[4].split("|");
    if (radix < 2 || radix > BASE62.length || count <= 0 || count > 50000) continue;
    const dict = new Map();
    for (let i = count - 1; i >= 0; i--) {
      const key = baseN(i, radix);
      dict.set(key, i < symtab.length && symtab[i] ? symtab[i] : key);
    }
    results.push(payload.replace(/\b\w+\b/g, (tok) => (dict.has(tok) ? dict.get(tok) : tok)));
  }
  return results;
}

async function fetchHtml(url, referer = "", timeoutMs = 12000, maxRedirects = 15) {
  let curUrl = normalizeUrl(url);
  if (!curUrl) return { status: 0, url: "", html: "" };
  const baseHeaders = {
    "User-Agent": USER_AGENT,
    Accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache, no-store, max-age=0",
    Pragma: "no-cache",
  };
  let curRef = referer ? normalizeUrl(referer) : "";
  const seen = new Set();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    for (let hop = 0; hop <= maxRedirects; hop++) {
      if (seen.has(curUrl)) return { status: 0, url: curUrl, html: "" };
      seen.add(curUrl);
      const headers = curRef ? { ...baseHeaders, Referer: curRef } : baseHeaders;
      const resp = await fetch(curUrl, {
        headers,
        redirect: "manual",
        signal: controller.signal,
      });
      if (resp.status >= 300 && resp.status < 400) {
        const loc = resp.headers.get("Location");
        if (!loc) return { status: resp.status, url: curUrl, html: "" };
        let nextUrl = "";
        try {
          nextUrl = normalizeUrl(new URL(loc, curUrl).toString());
        } catch {
          return { status: 0, url: "", html: "" };
        }
        if (!nextUrl) return { status: 0, url: "", html: "" };
        curUrl = nextUrl;
        continue;
      }
      const html = await resp.text();
      const safeHeaders = {};
      for (const name of ["content-type", "server", "cf-ray", "cf-mitigated", "retry-after", "x-cache", "via"]) {
        const value = resp.headers.get(name);
        if (value) safeHeaders[name] = value.slice(0, 160);
      }
      return { status: resp.status, url: curUrl, html: html.slice(0, 1_500_000), headers: safeHeaders };
    }
    return { status: 0, url: curUrl, html: "" };
  } catch {
    return { status: 0, url: curUrl, html: "" };
  } finally {
    clearTimeout(timer);
  }
}

async function followMetaRefresh(url, referer = "", maxHops = 3) {
  let curUrl = url;
  let curRef = referer;
  let res = { status: 0, url: curUrl, html: "" };
  for (let i = 0; i <= maxHops; i++) {
    res = await fetchHtml(curUrl, curRef);
    if (!res.html) break;
    if (res.html.length < 4096) {
      const m = res.html.match(META_REFRESH_RE);
      if (m && m[1]) {
        try {
          const target = normalizeUrl(new URL(cleanText(m[1]), res.url).toString());
          if (target && target !== res.url) {
            curRef = res.url;
            curUrl = target;
            continue;
          }
        } catch {
          // ignore invalid meta refresh url
        }
      }
    }
    break;
  }
  return res;
}

function decodeEmbeddedText(value) {
  return String(value || "")
    .replace(/\\u([0-9a-f]{4})/gi, (_, h) => String.fromCharCode(parseInt(h, 16)))
    .replace(/\\x([0-9a-f]{2})/gi, (_, h) => String.fromCharCode(parseInt(h, 16)))
    .replace(/\\\//g, "/")
    .replace(/&amp;/gi, "&")
    .replace(/&#x2f;/gi, "/")
    .replace(/&#47;/g, "/")
    .replace(/&colon;/gi, ":")
    .replace(/&sol;/gi, "/");
}

function addVideoCandidate(raw, referer, source, map) {
  const candidate = decodeEmbeddedText(raw)
    .replace(/^["'\s]+|["'\s]+$/g, "")
    .replace(/\\+["']/g, "");
  if (!candidate) return;
  let full = "";
  try {
    full = normalizeUrl(new URL(candidate, referer).toString());
  } catch {
    return;
  }
  if (!full || isAdOrJunk(full) || map.has(full)) return;
  const path = new URL(full).pathname.toLowerCase();
  if (!new RegExp("\\.(?:" + EXT_PART + ")$").test(path)) return;
  map.set(full, { url: full, format: detectFormat(full), referer, source });
}

function collectVideos(html, referer, source, map) {
  if (!html) return;
  const decoded = decodeEmbeddedText(cleanText(html));
  const texts = [decoded, ...unpackDeanEdwards(decoded).map((x) => decodeEmbeddedText(cleanText(x)))];

  for (const text of texts) {
    // Direct absolute URLs, including URLs embedded in JavaScript strings.
    VIDEO_RE.lastIndex = 0;
    let vm;
    while ((vm = VIDEO_RE.exec(text)) !== null) {
      addVideoCandidate(vm[0], referer, source, map);
    }

    // Relative/protocol-relative media URLs in common player configuration keys.
    const keyRe = /(?:file|src|source|hls|dash|manifest|contentUrl|videoUrl|media|stream|url)\s*["']?\s*[:=]\s*["']((?:https?:)?\/\/[^"'\\\s<>]+|\/[^"'\\\s<>]+\.(?:m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:\?[^"'\\\s<>]*)?)/gi;
    let km;
    while ((km = keyRe.exec(text)) !== null) {
      addVideoCandidate(km[1], referer, source, map);
    }

    // HTML media elements and lazy-loaded data attributes.
    const tagRe = /<(?:source|video|a|meta)\b[^>]*>/gi;
    let tm;
    while ((tm = tagRe.exec(text)) !== null) {
      const tag = tm[0];
      const attrs = /\b(?:src|href|content|data-src|data-url|data-file|data-video|data-hls|data-dash)\s*=\s*["']([^"']+)["']/gi;
      let am;
      while ((am = attrs.exec(tag)) !== null) {
        addVideoCandidate(am[1], referer, source, map);
      }
    }

    // JSON player payloads commonly stored in script blocks.
    const scriptRe = /<script\b[^>]*>([\s\S]*?)<\/script>/gi;
    let sm;
    while ((sm = scriptRe.exec(text)) !== null) {
      const body = sm[1];
      const jsonCandidates = [];
      try {
        jsonCandidates.push(JSON.parse(body.trim()));
      } catch {
        // Most script blocks are JavaScript, not standalone JSON.
      }
      const quotedUrlRe = /["']((?:https?:)?\/\/[^"']+|\/[^"']+)["']/gi;
      let qm;
      while ((qm = quotedUrlRe.exec(body)) !== null) {
        if (/\.(?:m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(qm[1])) {
          addVideoCandidate(qm[1], referer, source, map);
        }
      }
      const walk = (value, depth = 0) => {
        if (depth > 8 || value == null) return;
        if (typeof value === "string") {
          if (/\.(?:m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(value)) {
            addVideoCandidate(value, referer, source, map);
          }
        } else if (Array.isArray(value)) {
          for (const item of value.slice(0, 100)) walk(item, depth + 1);
        } else if (typeof value === "object") {
          for (const item of Object.values(value).slice(0, 100)) walk(item, depth + 1);
        }
      };
      for (const item of jsonCandidates) walk(item);
    }
  }
}
function extractIframes(html, baseUrl) {
  const seen = new Set();
  const out = [];
  const tagRe = /<iframe\b[^>]*>/gi;
  let tagMatch;
  while ((tagMatch = tagRe.exec(html || "")) !== null) {
    // Players often lazy-load iframe URLs into data-* attributes.
    const attrs = tagMatch[0].matchAll(/\b(?:src|data-src|data-url|data-lazy-src|data-iframe)\s*=\s*["']([^"']+)["']/gi);
    for (const attr of attrs) {
      const raw = decodeEmbeddedText(attr[1]).trim();
      if (!raw || raw === "about:blank" || raw.startsWith("javascript:")) continue;
      try {
        const full = normalizeUrl(new URL(raw, baseUrl).toString());
        if (!full || isAdOrJunk(full) || full === normalizeUrl(baseUrl) || seen.has(full)) continue;
        seen.add(full);
        out.push(full);
      } catch {
        // ignore invalid iframe URL
      }
    }
  }
  return out;
}

function extractScriptSources(html, baseUrl) {
  const seen = new Set();
  const out = [];
  const re = /<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>/gi;
  let m;
  while ((m = re.exec(html || "")) !== null) {
    try {
      const full = normalizeUrl(new URL(decodeEmbeddedText(m[1]), baseUrl).toString());
      if (!full || isAdOrJunk(full) || seen.has(full)) continue;
      seen.add(full);
      out.push(full);
    } catch {
      // ignore invalid script URL
    }
  }
  return out.slice(0, 8);
}

function extractArabHdEmbeds(html, baseUrl) {
  const decoded = decodeEmbeddedText(cleanText(html || ""));
  const found = new Set();
  // Arab HD may be exposed as an iframe, lazy attribute, anchor, or serialized player URL.
  const urlRe = /(?:https?:)?\/\/[^"'\s<>\\]+/gi;
  let match;
  while ((match = urlRe.exec(decoded)) !== null) {
    const raw = match[0].replace(/[),;]+$/, "");
    try {
      const full = normalizeUrl(new URL(raw.startsWith("//") ? "https:" + raw : raw, baseUrl).toString());
      if (!full) continue;
      const parsed = new URL(full);
      if (!/(^|\.)arabhd\./i.test(parsed.hostname)) continue;
      if (!/(?:^|\/)(?:embed|player|watch)(?:[-/.?]|$)/i.test(parsed.pathname + parsed.search)) continue;
      found.add(full);
    } catch { /* ignore malformed embedded URL */ }
  }
  for (const iframe of extractIframes(html || "", baseUrl)) {
    try {
      if (/(^|\.)arabhd\./i.test(new URL(iframe).hostname)) found.add(iframe);
    } catch { /* ignore malformed iframe URL */ }
  }
  return [...found];
}

function sortEmbeds(list) {
  const score = (u) => {
    const low = u.toLowerCase();
    if (low.includes("okhd.")) return 0;
    if (low.includes("arabhd.")) return 1;
    if (low.includes("cdnplus.")) return 2;
    if (low.includes("mp4plus.")) return 3;
    if (low.includes("albaplayer")) return 4;
    if (low.includes("film77.") || low.includes("vidoba.") || low.includes("vidmoly.")) return 6;
    return 5;
  };
  return [...new Set(list)].sort((a, b) => score(a) - score(b));
}

function rankVideos(videos) {
  // Final safety filter: never return known placeholder/ad assets as playable streams.
  const playable = videos.filter((v) => v && typeof v.url === "string" && !isAdOrJunk(v.url));
  const score = (v) => {
    const isMaster = v.url.toLowerCase().includes("master") ? 0 : 1;
    const fmt = v.format === "m3u8" ? 0 : v.format === "mp4" ? 1 : 2;
    return isMaster * 10 + fmt;
  };
  return playable.sort((a, b) => score(a) - score(b));
}

function parseExpiry(url) {
  try {
    const q = new URL(url).searchParams;
    const getNum = (k) => {
      for (const [pk, pv] of q.entries()) {
        if (pk.toLowerCase() === k) {
          const n = Number(pv);
          return Number.isFinite(n) && n > 0 ? n : 0;
        }
      }
      return 0;
    };
    const s = getNum("s");
    const e = getNum("e");
    if (s >= 1_000_000_000 && e > 0) {
      return e >= 1_000_000_000 ? Math.floor(e) : Math.floor(s + e);
    }
    for (const key of ["expires", "expire", "exp", "expiry", "e", "tms"]) {
      const v = getNum(key);
      if (v >= 1_000_000_000) {
        return v >= 100_000_000_000 ? Math.floor(v / 1000) : Math.floor(v);
      }
    }
  } catch {
    // ignore
  }
  return 0;
}

async function inspectExternalPlayerScripts(html, pageUrl, map, limit = 5) {
  // Inspect a small, bounded set of external scripts from both page and player frames.
  // Static inspection only: never execute remote JavaScript in the Worker.
  const scripts = extractScriptSources(html, pageUrl).slice(0, limit);
  for (const scriptUrl of scripts) {
    const script = await fetchHtml(scriptUrl, pageUrl, 5000, 5);
    if (script.status === 200 && script.html) {
      collectVideos(script.html, pageUrl, script.url, map);
    }
  }
}

async function extractEmbedUrl(embedUrl, referer, map, depth = 0) {
  if (depth > 2) return;
  const res = await fetchHtml(embedUrl, referer);
  if (res.status !== 200 || !res.html) return;
  collectVideos(res.html, res.url, res.url, map);
  await inspectExternalPlayerScripts(res.html, res.url, map, 5);

  const subs = sortEmbeds(extractIframes(res.html, res.url)).slice(0, 8);
  for (const sub of subs) {
    if (sub.toLowerCase().includes("albaplayer") && sub.toLowerCase().includes("serv=0")) continue;
    await extractEmbedUrl(sub, res.url, map, depth + 1);
  }
}

async function extractLarozaOrMycima(pageUrl, map) {
  const res = await followMetaRefresh(pageUrl);
  if (res.status !== 200 || !res.html) return;
  const u = new URL(res.url);
  const vid = (u.searchParams.get("vid") || "").trim();
  if (vid) {
    const base = `${u.protocol}//${u.host}`;
    let embedFallback = null;
    const emb = await fetchHtml(`${base}/embed.php?vid=${encodeURIComponent(vid)}`, res.url);
    if (emb.status === 200 && emb.html) {
      embedFallback = emb;
    }
    const beforePlay = map.size;
    const play = await fetchHtml(`${base}/play.php?vid=${encodeURIComponent(vid)}`, res.url);
    if (play.status === 200 && play.html) {
      collectVideos(play.html, play.url, play.url, map);
      const matches = cleanText(play.html).match(/https?:\/\/[^\s"'<>]+\/embed-[A-Za-z0-9_-]+\.html/gi) || [];
      // بعض صفحات Laroza تضع الخادم السليم بعد خوادم محجوبة أو بطيئة؛
      // افحص قائمة أوسع حتى نصل إلى mp4plus/الخوادم البديلة.
      const cands = sortEmbeds([...matches, ...extractIframes(play.html, play.url)]).slice(0, 12);
      for (const ifr of cands) {
        await extractEmbedUrl(ifr, play.url, map);
      }
    }
    if (map.size === beforePlay && embedFallback) {
      collectVideos(embedFallback.html, embedFallback.url, embedFallback.url, map);
      for (const ifr of sortEmbeds(extractIframes(embedFallback.html, embedFallback.url)).slice(0, 3)) {
        await extractEmbedUrl(ifr, embedFallback.url, map);
      }
    }
  }
  collectVideos(res.html, res.url, res.url, map);
  for (const ifr of sortEmbeds(extractIframes(res.html, res.url)).slice(0, 3)) {
    await extractEmbedUrl(ifr, res.url, map);
  }
}

async function extractQeseh(pageUrl, map, env) {
  // Qesen pages may be temporarily unavailable while the watch URL still
  // contains the encoded server list. Prefer that query parameter over page HTML.
  let res = await fetchHtml(pageUrl);
  if (res.status === 200 && res.html) {
    collectVideos(res.html, originReferer(res.url), res.url, map);
    // Continue into the encoded server list even if the page itself exposed
    // one playable server; Qesen may offer additional independent providers.
  }

  let postB64 = "";
  try {
    postB64 = new URL(pageUrl).searchParams.get("post") || "";
  } catch { /* ignore invalid URL */ }
  if (!postB64 && res.status === 200 && res.html) {
    const m = cleanText(res.html).match(/https?:\/\/qesen\.net\/watch\?post=([A-Za-z0-9+/=_-]+)/);
    if (m) postB64 = m[1];
  }

  if (!postB64) {
    if (res.status === 200 && res.html) {
      for (const ifr of sortEmbeds(extractIframes(res.html, res.url)).slice(0, 3)) {
        await extractEmbedUrl(ifr, originReferer(res.url), map);
        if (map.size > 0) return;
      }
    }
    return;
  }

  // Try the canonical watch page if available, but do not depend on it:
  // some Qesen responses show a maintenance page while the encoded server
  // configuration remains usable.
  const qesenUrl = `https://qesen.net/watch?post=${postB64}`;
  const qres = await fetchHtml(qesenUrl, res.url || pageUrl);
  if (qres.status === 200 && qres.html) {
    for (const ifr of sortEmbeds(extractIframes(qres.html, qres.url)).slice(0, 3)) {
      await extractEmbedUrl(ifr, originReferer(qres.url), map);
      // Do not stop here: still inspect the encoded provider list below.
    }
  }

  try {
    const padded = postB64.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (postB64.length % 4)) % 4);
    const bytes = Uint8Array.from(atob(padded), (ch) => ch.charCodeAt(0));
    const data = JSON.parse(new TextDecoder().decode(bytes));
    for (const sv of data.servers || []) {
      const name = String(sv.name || "").toLowerCase();
      const id = String(sv.id || "").trim();
      let candidate = "";

      if (name.includes("arab") && id && !/^https?:\/\//i.test(id)) {
        candidate = `https://arabhd.onl/embed-${encodeURIComponent(id)}.html`;
      } else if ((name.includes("estream") || name === "stream") && id && !/^https?:\/\//i.test(id)) {
        // Observed Qesen estream provider embed pattern.
        candidate = `https://arabveturk.com/embed-${encodeURIComponent(id)}.html`;
      } else if (name.includes("express") && /^https?:\/\//i.test(id)) {
        candidate = id;
      } else if ((name === "ok" || name.includes("ok.ru")) && /^\d+$/.test(id)) {
        // Qesen OK provider uses the public OK.ru video page for numeric IDs.
        candidate = `https://ok.ru/video/${encodeURIComponent(id)}`;
      }

      if (!candidate) continue;
      // Keep each server's extraction isolated so a successful earlier
      // server does not prevent later configured servers from being tested.
      const serverMap = new Map();
      await extractEmbedUrl(candidate, "https://qesen.net/", serverMap);

      // Some providers expose HLS only after their player JavaScript runs.
      // Use the browser fallback on this server embed, not on the maintenance
      // page. Popups remain blocked by the browser handler.
      if (serverMap.size === 0 && env && env.BROWSER) {
        await extractWithCloudBrowser(candidate, env, serverMap);
      }

      for (const [videoUrl, video] of serverMap) {
        if (!map.has(videoUrl)) map.set(videoUrl, video);
      }
    }
  } catch {
    // ignore malformed base64 or unsupported server entries
  }
}

async function extractAkwamSs(pageUrl, map) {
  const res = await fetchHtml(pageUrl);
  if (res.status !== 200 || !res.html) return;
  collectVideos(res.html, res.url, res.url, map);
  if (map.size > 0) return;
  const watchLinks = [...new Set(cleanText(res.html).match(/https?:\/\/[^\s"'<>]+\/watch\/[^\s"'<>]+/g) || [])];
  for (const wl of watchLinks.slice(0, 2)) {
    const wres = await fetchHtml(wl, res.url);
    if (wres.status === 200 && wres.html) {
      collectVideos(wres.html, wres.url, wres.url, map);
      if (map.size > 0) return;
    }
  }
}

async function extractAlooy(pageUrl, map) {
  const res = await fetchHtml(pageUrl);
  if (res.status !== 200 || !res.html) return;
  collectVideos(res.html, res.url, res.url, map);
  if (map.size > 0) return;
  const alba = cleanText(res.html).match(/https?:\/\/[^\s"'<>]+\/albaplayer\/[^\s"'<>]+/gi) || [];
  const cands = sortEmbeds([...extractIframes(res.html, res.url), ...alba]).slice(0, 3);
  for (const cand of cands) {
    await extractEmbedUrl(cand, originReferer(res.url), map);
    if (map.size > 0) return;
  }
}

async function extractGeneric(pageUrl, map) {
  const res = await followMetaRefresh(pageUrl);
  if (res.status !== 200 || !res.html) return;
  const originRef = originReferer(res.url);
  collectVideos(res.html, originRef, res.url, map);
  // Generic sites may load their player configuration from external JS on the top-level page.
  await inspectExternalPlayerScripts(res.html, res.url, map, 8);
  if (map.size > 0) return;

  // Krmzi stores its ordered player list in a Qesen gateway URL inside the
  // episode markup. Route that URL through the existing Qesen provider handler.
  const decodedPlayerHtml = decodeEmbeddedText(res.html).replace(/\\\\\//g, "/");
  const qesenLinks = [...new Set(
    decodedPlayerHtml.match(/https?:\/\/qesen\.net\/[^"'<>\s]+/gi) || []
  )];
  for (const link of qesenLinks) {
    try {
      const parsed = new URL(link);
      if (parsed.hostname.toLowerCase() !== "qesen.net" || !parsed.searchParams.has("post")) continue;
      await extractQeseh(parsed.toString(), map);
      if (map.size > 0) return;
    } catch { /* ignore malformed gateway URLs */ }
  }

  // Krmzi can also expose a standalone Arab HD player URL. Reuse the existing embed extractor.
  const arabHdEmbeds = extractArabHdEmbeds(res.html, res.url);
  for (const ifr of arabHdEmbeds) {
    await extractEmbedUrl(ifr, originRef, map, 0);
    if (map.size > 0) return;
  }

  // Some providers expose player configuration on an intermediate page or nested iframe.
  const embeds = sortEmbeds(extractIframes(res.html, res.url)).slice(0, 8);
  for (const ifr of embeds) {
    await extractEmbedUrl(ifr, originRef, map, 0);
    if (map.size > 0) return;
  }
}
function classifyPageResponse(status, html, headers = {}) {
  const source = String(html || "").slice(0, 20000).toLowerCase();
  const titleMatch = String(html || "").match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
  const title = titleMatch
    ? decodeEmbeddedText(titleMatch[1]).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim().slice(0, 180)
    : "";
  let category = "unknown";
  let reason = "لم تظهر علامة واضحة على سبب الرفض.";
  if (status === 401) {
    category = "authentication_required";
    reason = "الخادم يطلب مصادقة أو جلسة دخول.";
  } else if (status === 403 && /cf-mitigated|cloudflare|just a moment|checking your browser|attention required|challenge-platform|captcha|verify you are human|bot detection|automated requests/i.test(source + " " + JSON.stringify(headers))) {
    category = "automated_traffic_protection";
    reason = "الاستجابة تتضمن مؤشرات حماية آلية أو تحدّي تحقق.";
  } else if (status === 403 && /access denied|request blocked|forbidden|not allowed|you have been blocked|permission denied/i.test(source)) {
    category = "access_policy_denial";
    reason = "الصفحة تشير إلى رفض وصول أو سياسة صلاحيات.";
  } else if (status === 403) {
    category = "forbidden_unspecified";
    reason = "الخادم رفض الطلب، لكن الاستجابة لا تكشف السبب بدقة.";
  } else if (status === 429) {
    category = "rate_limited";
    reason = "الخادم يشير إلى كثرة الطلبات أو تحديد المعدل.";
  } else if (status >= 500) {
    category = "origin_server_error";
    reason = "الخادم أو وسيط أمامه أعاد خطأً داخلياً.";
  } else if (status >= 200 && status < 300) {
    category = "success";
    reason = "تم الوصول إلى الصفحة بنجاح.";
  }

  const visibleText = String(html || "")
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;|&#160;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 500);

  return { category, reason, title, response_excerpt: visibleText };
}

async function diagnosePage(rawUrl) {
  const norm = normalizeUrl(rawUrl);
  if (!norm) return { ok: false, error: "Invalid or disallowed URL" };
  const top = await followMetaRefresh(norm);
  const report = {
    ok: top.status === 200 && Boolean(top.html),
    page_url: norm,
    final_url: top.url,
    page_status: top.status,
    page_bytes: top.html.length,
    response_headers: top.headers || {},
    diagnosis: classifyPageResponse(top.status, top.html, top.headers || {}),
    direct_candidates: 0,
    scripts: [],
    iframes: [],
  };
  if (!top.html) return report;

  const topMap = new Map();
  collectVideos(top.html, top.url, top.url, topMap);
  report.direct_candidates = topMap.size;

  // Diagnostic-only inventory of Arab HD references and player-related markup.
  const decodedPage = decodeEmbeddedText(top.html);
  // Diagnostic: expose the exact Qesen gateway URL and its ordered server
  // descriptors found in the episode HTML, without exposing cookies/session data.
  const qesenDiagnostics = [];
  const qesenMatches = decodedPage.match(/https?:\\/\\/qesen\\.net\\/[^"'<>\\s]+/gi) || [];
  for (const rawLink of [...new Set(qesenMatches)].slice(0, 5)) {
    const cleanLink = rawLink.replace(/&amp;/gi, "&").replace(/[),;]+$/, "");
    const item = { url: cleanLink.slice(0, 1200), servers: [] };
    try {
      const parsed = new URL(cleanLink);
      const encoded = parsed.searchParams.get("post") || "";
      if (encoded) {
        const padded = encoded.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (encoded.length % 4)) % 4);
        const bytes = Uint8Array.from(atob(padded), (ch) => ch.charCodeAt(0));
        const config = JSON.parse(new TextDecoder().decode(bytes));
        item.servers = (config.servers || []).slice(0, 8).map((server) => ({
          name: String(server.name || "").slice(0, 60),
          id: String(server.id || "").slice(0, 240)
        }));
      }
    } catch (error) {
      item.decode_error = String(error && error.message ? error.message : error).slice(0, 160);
    }
    qesenDiagnostics.push(item);
  }
  report.player_markup_hints.push({ term: "qesen_gateway_diagnostic", snippet: JSON.stringify(qesenDiagnostics).slice(0, 4500) });
  const arabRefs = [];
  const arabRe = /https?:\\?\\?\\?\/\\?\\?\\?\/[^"'\\s<>]+/gi;
  let arabMatch;
  while ((arabMatch = arabRe.exec(decodedPage)) !== null) {
    const raw = arabMatch[0].replace(/\\\\\//g, "/").replace(/[),;]+$/, "");
    if (/arabhd\\./i.test(raw) && arabRefs.length < 20) arabRefs.push(raw.slice(0, 500));
  }
  report.arabhd_references = [...new Set(arabRefs)];
  const playerTerms = /arabhd|player|iframe|embed|video|stream|server|watch|ajax|wp-json|admin-ajax|m3u8/ig;
  report.player_markup_hints = [];
  report.player_markup_hints.push(...["modern-player-container", "vo_postID", "vo_dir", "play-button", "player-data", "data-player", "data-embed", "arabhd"].map((term) => {
    const at = decodedPage.toLowerCase().indexOf(term.toLowerCase());
    return at >= 0 ? { term, snippet: decodedPage.slice(Math.max(0, at - 350), Math.min(decodedPage.length, at + 1400)).replace(/\\s+/g, " ").slice(0, 1500) } : null;
  }).filter(Boolean));
  // Keep raw HTML here: player bootstrap scripts and data attributes can be
  // altered by text decoding, so inspect the original response as well.
  const rawPlayerAt = top.html.search(/class=["'][^"']*getEmbed/i);
  report.player_html_snippet = rawPlayerAt >= 0
    ? top.html.slice(Math.max(0, rawPlayerAt - 500), rawPlayerAt + 9500)
    : "";
  report.inline_scripts = [...top.html.matchAll(/<script\b(?![^>]*\bsrc\s*=)[^>]*>([\s\S]*?)<\/script>/gi)]
    .map((m) => m[1].trim()).filter((s) => s.length > 20)
    .map((s) => s.slice(0, 4000)).slice(0, 20);
  let hint;
  while ((hint = playerTerms.exec(decodedPage)) !== null && report.player_markup_hints.length < 30) {
    const from = Math.max(0, hint.index - 100);
    const to = Math.min(decodedPage.length, hint.index + hint[0].length + 180);
    report.player_markup_hints.push(decodedPage.slice(from, to).replace(/\\s+/g, " ").slice(0, 320));
  }

  for (const scriptUrl of extractScriptSources(top.html, top.url).slice(0, 8)) {
    const s = await fetchHtml(scriptUrl, top.url, 5000, 5);
    const found = new Map();
    if (s.status === 200 && s.html) collectVideos(s.html, top.url, s.url, found);
    report.scripts.push({
      url: scriptUrl,
      status: s.status,
      final_url: s.url,
      bytes: s.html.length,
      media_candidates: found.size,
    });
  }

  for (const iframeUrl of extractIframes(top.html, top.url).slice(0, 8)) {
    const frame = await fetchHtml(iframeUrl, top.url, 7000, 8);
    const found = new Map();
    if (frame.status === 200 && frame.html) collectVideos(frame.html, frame.url, frame.url, found);
    report.iframes.push({
      url: iframeUrl,
      status: frame.status,
      final_url: frame.url,
      bytes: frame.html.length,
      media_candidates: found.size,
      nested_iframes: frame.html ? extractIframes(frame.html, frame.url).slice(0, 5) : [],
      scripts: frame.html ? extractScriptSources(frame.html, frame.url).slice(0, 5) : [],
    });
  }
  return report;
}

async function extractWithCloudBrowser(rawUrl, env, map) {
  if (!env || !env.BROWSER) return { attempted: false };

  let browser;
  let report = { attempted: true, status: 0, title: "", excerpt: "", error: "", server_candidates: 0, servers_tried: 0, candidate_details: [], server_attempts: [], popups_observed: [], post_requests: [], post_responses: [] };
  try {
    browser = await puppeteer.launch(env.BROWSER);
    const page = await browser.newPage();
    await page.setUserAgent(USER_AGENT);
    await page.setDefaultNavigationTimeout(18000);

    // Record popup metadata without navigating to popup destinations; close them to avoid following ads.
    page.on("popup", async (popup) => {
      try {
        const popupUrl = popup.url();
        let safe = "";
        try { const u = new URL(popupUrl); safe = `${u.origin}${u.pathname}`; } catch { safe = popupUrl.slice(0, 160); }
        report.popups_observed.push(safe);
        await popup.close();
      } catch { /* ignore popup inspection/close errors */ }
    });

    // Observe media requests produced by normal page/player JavaScript.
    page.on("request", (request) => {
      try {
        if (request.method() !== "POST") return;
        const requestUrl = new URL(request.url());
        const body = request.postData() || "";
        const keys = [...new Set([...body.matchAll(/(?:^|&)name(?:=|%3D)/gi)].map((m) => m[0]))];
        report.post_requests.push({
          method: request.method(),
          url: requestUrl.origin + requestUrl.pathname,
          resource_type: request.resourceType(),
          body_length: body.length,
          has_player_choice: /(?:^|&)player_choice(?:=|%3D)/i.test(body),
        });
      } catch { /* ignore request inspection errors */ }
    });

    page.on("response", (response) => {
      try {
        const request = response.request();
        if (request.method() === "POST") {
          const responseUrl = new URL(response.url());
          report.post_responses.push({
            url: responseUrl.origin + responseUrl.pathname,
            status: response.status(),
            resource_type: request.resourceType(),
          });
        }
        addVideoCandidate(response.url(), page.url(), "cloud-browser-media-response", map);
      } catch {
        // Ignore responses that disappear during navigation.
      }
    });

    let response = null;
    try {
      response = await page.goto(rawUrl, { waitUntil: "domcontentloaded", timeout: 18000 });
    } catch (navigationError) {
      // A slow page may still have a usable partial DOM; keep inspecting it after the navigation timeout.
      report.error = String(navigationError && navigationError.message ? navigationError.message : navigationError).slice(0, 300);
    }
    report.status = response ? response.status() : 0;

    const waitBriefly = async () => new Promise((resolve) => setTimeout(resolve, 5000));
    const takeSnapshot = async (source) => {
      const snapshot = await source.evaluate(() => ({
        html: document.documentElement ? document.documentElement.outerHTML : "",
        title: document.title || "",
        excerpt: (document.body ? document.body.innerText : "").slice(0, 500),
        media: Array.from(document.querySelectorAll("video, source")).map((el) => ({
          src: el.currentSrc || el.src || el.getAttribute("src") || "",
        })).filter((x) => x.src),
        resources: performance.getEntriesByType("resource")
          .map((entry) => entry.name)
          .filter((name) => /\.(m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(name))
          .slice(0, 100),
      }));
      if (snapshot.html) collectVideos(snapshot.html, source.url(), source.url(), map);
      for (const item of snapshot.media || []) {
        addVideoCandidate(item.src, source.url(), "cloud-browser-media-element", map);
      }
      for (const resourceUrl of snapshot.resources || []) {
        addVideoCandidate(resourceUrl, source.url(), "cloud-browser-network-resource", map);
      }
      return snapshot;
    };

    await waitBriefly();
    let snapshot = await takeSnapshot(page);
    report.title = String(snapshot.title || "").slice(0, 180);
    report.excerpt = String(snapshot.excerpt || "").slice(0, 500);

    // Select only controls whose labels/attributes indicate a viewing server.
    const candidates = await page.evaluate(() => {
      const serverWords = /server|source|player|watch|play|stream|مشاهدة|شاهد|سيرفر|سيرفرات|مشغل|تشغيل|الجودة|جودة|السيرفر/i;
      const adWords = /advert|ads?|popup|sponsor|اعلان|إعلان|اشترك|تحميل برنامج/i;
      const nodes = Array.from(document.querySelectorAll(
        "button, [role='button'], a, [data-server], [data-embed], [data-url]"
      ));
      const out = [];
      for (const el of nodes) {
        if (out.length >= 8) break;
        const text = (el.innerText || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 120);
        const attrs = [
          el.getAttribute("title"), el.getAttribute("aria-label"),
          el.getAttribute("data-server"), el.getAttribute("data-embed"),
          el.getAttribute("data-url"), el.getAttribute("class")
        ].filter(Boolean).join(" ");
        const combined = (text + " " + attrs).trim();
        if (!combined || adWords.test(combined) || !serverWords.test(combined)) continue;
        const href = el.tagName.toLowerCase() === "a" ? (el.href || "") : "";
        if (href && !/^https?:\/\//i.test(href)) continue;
        const index = out.length;
        el.setAttribute("data-azan-server-candidate", String(index));
        const form = el.closest("form");
        out.push({
          index, text: text || attrs.slice(0, 80), href,
          element: el.outerHTML.slice(0, 700),
          form: form ? {
            action: form.action || "",
            method: (form.method || "get").toUpperCase(),
            enctype: form.enctype || "",
            id: form.id || "",
            className: String(form.className || "").slice(0, 160),
            html: form.outerHTML.slice(0, 1400)
          } : null
        });
      }
      return out;
    });
    report.server_candidates = candidates.length;
    report.candidate_details = candidates.map((candidate) => ({ index: candidate.index, label: String(candidate.text || "").slice(0, 100), has_href: Boolean(candidate.href), href_host: (() => { try { return new URL(candidate.href).host; } catch { return ""; } })(), element: candidate.element, form: candidate.form }));

    for (const candidate of candidates) {
      if (map.size > 0 || report.servers_tried >= 6) break;
      report.servers_tried += 1;
      const attempt = { index: candidate.index, label: String(candidate.text || "").slice(0, 100), start_url: page.url(), popup_count_before: report.popups_observed.length, post_request_count_before: report.post_requests.length, post_response_count_before: report.post_responses.length, frame_urls: [], media_count_before: map.size, form: candidate.form || null, outcome: "started" };
      try {
        if (page.url() !== rawUrl) {
          await page.goto(rawUrl, { waitUntil: "domcontentloaded", timeout: 12000 });
          await waitBriefly();
        }
        // Re-identify candidates before every click because player tabs may rebuild the DOM.
        const selector = await page.evaluate((wantedIndex) => {
          const serverWords = /server|source|player|watch|play|stream|مشاهدة|شاهد|سيرفر|سيرفرات|مشغل|تشغيل|الجودة|جودة|السيرفر/i;
          const adWords = /advert|ads?|popup|sponsor|اعلان|إعلان|اشترك|تحميل برنامج/i;
          const nodes = Array.from(document.querySelectorAll("button, [role='button'], a, [data-server], [data-embed], [data-url]"));
          const matches = [];
          for (const el of nodes) {
            const text = (el.innerText || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 120);
            const attrs = [el.getAttribute("title"), el.getAttribute("aria-label"), el.getAttribute("data-server"), el.getAttribute("data-embed"), el.getAttribute("data-url"), el.getAttribute("class")].filter(Boolean).join(" ");
            const combined = (text + " " + attrs).trim();
            if (!combined || adWords.test(combined) || !serverWords.test(combined)) continue;
            if (el.tagName.toLowerCase() === "a" && el.href && !/^https?:\/\//i.test(el.href)) continue;
            matches.push(el);
            if (matches.length >= 8) break;
          }
          const el = matches[wantedIndex];
          if (!el) return "";
          el.setAttribute("data-azan-server-candidate", String(wantedIndex));
          return '[data-azan-server-candidate="' + wantedIndex + '"]';
        }, candidate.index);
        if (!selector) {
          attempt.outcome = "candidate_missing_after_dom_update";
          report.server_attempts.push(attempt);
          continue;
        }
        await page.evaluate(() => {
          if (window.__azanSubmitEvents) return;
          window.__azanSubmitEvents = [];
          document.addEventListener("submit", (event) => {
            const form = event.target;
            const submitter = event.submitter || null;
            window.__azanSubmitEvents.push({
              action: form && form.action || "",
              method: form && form.method || "get",
              submitter_name: submitter && submitter.name || "",
              submitter_value: submitter && submitter.value || "",
              default_prevented_at_capture: event.defaultPrevented
            });
          }, true);
        });
        await page.evaluate((sel) => {
          const el = document.querySelector(sel);
          if (el && el.isConnected) el.click();
        }, selector);
        await waitBriefly();
        attempt.submit_events = await page.evaluate(() => (window.__azanSubmitEvents || []).slice(-5));
        attempt.post_requests = report.post_requests.slice(attempt.post_request_count_before);
        attempt.post_responses = report.post_responses.slice(attempt.post_response_count_before);
        snapshot = await takeSnapshot(page);
        if (!report.title && snapshot.title) report.title = String(snapshot.title).slice(0, 180);
        if (!report.excerpt && snapshot.excerpt) report.excerpt = String(snapshot.excerpt).slice(0, 500);

        attempt.page_url_after_click = page.url();
        attempt.title_after_click = String(snapshot.title || "").slice(0, 140);
        attempt.excerpt_after_click = String(snapshot.excerpt || "").slice(0, 700);
        attempt.html_length_after_click = String(snapshot.html || "").length;
        attempt.dom_iframes_after_click = await page.evaluate(() =>
          Array.from(document.querySelectorAll("iframe")).slice(0, 12).map((el) => {
            let src = "";
            try { const u = new URL(el.src || el.getAttribute("src") || "", location.href); src = u.origin + u.pathname; } catch {}
            return { src, title: String(el.title || "").slice(0, 100), name: String(el.name || "").slice(0, 80) };
          })
        );
        attempt.dom_media_after_click = await page.evaluate(() =>
          Array.from(document.querySelectorAll("video, source")).slice(0, 12).map((el) => ({
            tag: el.tagName.toLowerCase(),
            src: (() => { try { const u = new URL(el.currentSrc || el.src || el.getAttribute("src") || "", location.href); return u.origin + u.pathname; } catch { return ""; } })(),
            type: String(el.type || el.getAttribute("type") || "").slice(0, 80)
          }))
        );
        for (const frame of page.frames().slice(1, 9)) {
          try { const fu = new URL(frame.url()); attempt.frame_urls.push(`${fu.origin}${fu.pathname}`); } catch { /* ignore invalid frame URL */ }
          try {
            const frameHtml = await frame.content();
            if (frameHtml) collectVideos(frameHtml, frame.url(), frame.url(), map);
            const frameResources = await frame.evaluate(() =>
              performance.getEntriesByType("resource").map((entry) => entry.name)
                .filter((name) => /\.(m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(name))
                .slice(0, 50)
            );
            for (const resourceUrl of frameResources || []) {
              addVideoCandidate(resourceUrl, frame.url(), "cloud-browser-frame-resource", map);
            }
          } catch {
            // Cross-origin or detached frames may not be inspectable.
          }
        }
        attempt.media_count_after = map.size;
        attempt.popups_observed = report.popups_observed.length - attempt.popup_count_before;
        attempt.outcome = map.size > attempt.media_count_before ? "media_found" : "no_media_detected";
      } catch (attemptError) {
        attempt.outcome = "attempt_error";
        attempt.error = String(attemptError && attemptError.message ? attemptError.message : attemptError).slice(0, 180);
      }
      report.server_attempts.push(attempt);
    }

    // Krmzi may keep its stream behind a player overlay and start media
    // requests only after a user-like play activation. Try common player
    // controls on the main document and same-origin frames, then inspect media.
    if (map.size === 0 && new URL(rawUrl).hostname.toLowerCase().endsWith("krmzi.org")) {
      const playSelectors = [
        ".vjs-big-play-button", ".jw-display", ".jw-icon-playback",
        ".plyr__control--overlaid", ".mejs__overlay-button",
        ".playerjs__play", ".play-button", ".play-btn",
        "[data-action='play']", "[aria-label*='play' i]",
        "[aria-label*='تشغيل' i]", "[title*='play' i]",
        "[title*='تشغيل' i]", "[class*='play-button' i]",
        "[class*='playbtn' i]", "[id*='play' i]"
      ];
      for (const source of [page, ...page.frames().slice(1, 7)]) {
        if (map.size > 0) break;
        for (const selector of playSelectors) {
          if (map.size > 0) break;
          try {
            const clicked = await source.evaluate((sel) => {
              const el = Array.from(document.querySelectorAll(sel)).find((node) => {
                const rect = node.getBoundingClientRect();
                const style = getComputedStyle(node);
                return rect.width > 0 && rect.height > 0 &&
                  style.visibility !== "hidden" && style.display !== "none";
              });
              if (!el) return false;
              el.click();
              return true;
            }, selector);
            if (!clicked) continue;
            await waitBriefly();
            const snapshot = await takeSnapshot(source);
            if (snapshot.html) collectVideos(snapshot.html, source.url(), source.url(), map);
            const resources = await source.evaluate(() => performance.getEntriesByType("resource")
              .map((entry) => entry.name)
              .filter((name) => /\.(m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(name))
              .slice(0, 80));
            for (const resourceUrl of resources || []) {
              addVideoCandidate(resourceUrl, source.url(), "krmzi-player-activation-resource", map);
            }
            for (const frame of page.frames().slice(1, 9)) {
              try {
                const frameHtml = await frame.content();
                if (frameHtml) collectVideos(frameHtml, frame.url(), frame.url(), map);
                const frameResources = await frame.evaluate(() => performance.getEntriesByType("resource")
                  .map((entry) => entry.name)
                  .filter((name) => /\.(m3u8|mp4|mpd|webm|mkv|mov|m3u)(?:[?#]|$)/i.test(name))
                  .slice(0, 50));
                for (const resourceUrl of frameResources || []) {
                  addVideoCandidate(resourceUrl, frame.url(), "krmzi-player-frame-resource", map);
                }
              } catch { /* detached or cross-origin player frame */ }
            }
          } catch { /* try another known player overlay */ }
        }
      }
    }

    if (map.size === 0) {
      await waitBriefly();
      await takeSnapshot(page);
    }
    return report;
  } catch (error) {
    report.error = String(error && error.message ? error.message : error).slice(0, 300);
    return report;
  } finally {
    if (browser) {
      try { await browser.close(); } catch { /* ignore close errors */ }
    }
  }
}
async function extractPage(rawUrl, env) {
  const norm = normalizeUrl(rawUrl);
  if (!norm) {
    return { ok: false, error: "Invalid or disallowed URL" };
  }
  const u = new URL(norm);
  const host = u.hostname.toLowerCase();
  const path = u.pathname.toLowerCase();

  if (new RegExp(`\\.(?:${EXT_PART})$`).test(path)) {
    return {
      ok: true,
      page_url: norm,
      url: norm,
      direct_url: norm,
      format: detectFormat(norm),
      referer: norm,
      expires_at: parseExpiry(norm),
      extractor: "http-worker",
      videos: [{ url: norm, format: detectFormat(norm), referer: norm, source: "direct" }],
    };
  }

  const map = new Map();
  if (host.endsWith("krmzi.org")) {
    // Krmzi gets normal HTML/iframe/script extraction first; the browser
    // fallback above then activates its player overlay and records media.
    await extractGeneric(norm, map);
  } else if (host.includes("laroza") || host.includes("mycima")) {
    await extractLarozaOrMycima(norm, map);
  } else if (host.endsWith("qeseh.net") || host.endsWith("qesen.net")) {
    await extractQeseh(norm, map, env);
  } else if (host.endsWith("akwam.ss")) {
    await extractAkwamSs(norm, map);
  } else if (host.endsWith("alooy.skin")) {
    await extractAlooy(norm, map);
  } else {
    await extractGeneric(norm, map);
  }

  if (map.size === 0 && env && env.BROWSER) {
    const browserReport = await extractWithCloudBrowser(norm, env, map);
    if (map.size === 0) {
      const challengeText = /captcha|verify you are human|just a moment|checking your browser|access denied/i.test(
        (browserReport.title || "") + " " + (browserReport.excerpt || "")
      );
      if (challengeText) browserReport.error = browserReport.error || "The rendered page still requires a site verification step.";
    }
    // Keep a concise report for diagnostics without exposing cookies or session data.
    var browserDiagnostic = browserReport;
  }

  const videos = rankVideos([...map.values()]);
  if (videos.length === 0) {
    return {
      ok: false,
      page_url: norm,
      error: "No direct stream found via HTTP or cloud browser",
      browser: typeof browserDiagnostic === "undefined" ? { attempted: false } : browserDiagnostic,
    };
  }
  const best = videos[0];
  const expiresAt = parseExpiry(best.url);
  const nowSec = Math.floor(Date.now() / 1000);
  return {
    ok: true,
    page_url: norm,
    url: best.url,
    direct_url: best.url,
    format: best.format,
    referer: best.referer,
    expires_at: expiresAt,
    ttl_seconds: expiresAt > nowSec ? expiresAt - nowSec : 0,
    extractor: "http-worker",
    videos,
  };
}

function checkAuth(request, env, urlObj) {
  const required = env && env.WORKER_TOKEN ? String(env.WORKER_TOKEN).trim() : "";
  if (!required) return true;
  const auth = request.headers.get("Authorization") || "";
  if (auth === `Bearer ${required}`) return true;
  if (urlObj.searchParams.get("token") === required) return true;
  return false;
}

function computeCacheSeconds(payload) {
  if (!payload || !payload.ok) return 0;
  const ttl = Number(payload.ttl_seconds || 0);
  if (ttl > 0) {
    // لا نُبقي الرابط في الكاش إذا بقي على انتهائه أقل من 5 دقائق
    const safe = Math.max(0, Math.min(ttl - 300, ttl >= 21600 ? 3600 : 600));
    return safe;
  }
  return 1800; // 30 دقيقة للروابط الدائمة
}

async function publishExtractedLink(env, pageUrl, result) {
  const token = env && env.GITHUB_PUBLISH_TOKEN
    ? String(env.GITHUB_PUBLISH_TOKEN).trim()
    : "";
  if (!token || !result || !result.ok) return false;

  const directUrl = String(result.direct_url || result.url || "").trim();
  if (!/^https?:\/\//i.test(directUrl)) return false;

  const payload = {
    page_url: String(pageUrl || result.page_url || "").trim(),
    direct_url: directUrl,
    referer: String(result.referer || pageUrl || "").trim(),
    format: String(result.format || detectFormat(directUrl)),
    expires_at: Number(result.expires_at || 0),
    ttl_seconds: Number(result.ttl_seconds || 0),
  };
  const response = await fetch(
    "https://api.github.com/repos/lolomiq2024-collab/azan/dispatches",
    {
      method: "POST",
      headers: {
        "Accept": "application/vnd.github+json",
        "Authorization": `Bearer ${token}`,
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "Azan-Preview-Link-Publisher",
      },
      body: JSON.stringify({
        event_type: "publish-extracted-link",
        client_payload: payload,
      }),
    }
  );
  if (!response.ok) {
    throw new Error(`GitHub repository_dispatch returned HTTP ${response.status}`);
  }
  return true;
}

async function inspectHlsMasterPlaylist(playlistUrl, referer) {
  try {
    const parsed = new URL(playlistUrl);
    if (parsed.protocol !== "https:" || !parsed.pathname.toLowerCase().endsWith(".m3u8")) {
      return { ok: false, error: "Extracted URL is not a valid HTTPS HLS playlist." };
    }
    const response = await fetch(parsed.href, {
      headers: {
        "Accept": "application/vnd.apple.mpegurl, application/x-mpegURL, */*",
        "Referer": referer || parsed.origin + "/",
        "User-Agent": "Mozilla/5.0",
      },
      redirect: "follow",
    });
    const body = await response.text();
    if (!response.ok) {
      return { ok: false, status: response.status, error: "Playlist request failed." };
    }
    if (!body.includes("#EXTM3U")) {
      return { ok: false, status: response.status, error: "Response is not an HLS playlist.", response_excerpt: body.slice(0, 240) };
    }
    const lines = body.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const variants = [];
    for (let i = 0; i < lines.length; i++) {
      if (!lines[i].startsWith("#EXT-X-STREAM-INF:")) continue;
      const attrs = lines[i].slice("#EXT-X-STREAM-INF:".length);
      let next = null;
      for (let j = i + 1; j < lines.length; j++) {
        if (!lines[j].startsWith("#")) {
          next = lines[j];
          break;
        }
      }
      if (!next) continue;
      const resolution = (attrs.match(/(?:^|,)RESOLUTION=(\d+x\d+)/i) || [])[1] || null;
      const bandwidth = Number((attrs.match(/(?:^|,)BANDWIDTH=(\d+)/i) || [])[1] || 0) || null;
      const averageBandwidth = Number((attrs.match(/(?:^|,)AVERAGE-BANDWIDTH=(\d+)/i) || [])[1] || 0) || null;
      variants.push({
        resolution,
        width: resolution ? Number(resolution.split("x")[0]) : null,
        height: resolution ? Number(resolution.split("x")[1]) : null,
        bandwidth,
        average_bandwidth: averageBandwidth,
        playlist_url: new URL(next, response.url || parsed.href).href,
      });
    }
    return {
      ok: true,
      status: response.status,
      playlist_type: variants.length ? "master" : "media",
      variant_count: variants.length,
      variants,
      has_480p: variants.some((item) => item.height === 480),
      content_type: response.headers.get("content-type") || null,
    };
  } catch (error) {
    return { ok: false, error: String(error && error.message || error).slice(0, 240) };
  }
}
function scheduleLinkPublish(ctx, env, pageUrl, result) {
  if (!ctx || typeof ctx.waitUntil !== "function") return;
  ctx.waitUntil(
    publishExtractedLink(env, pageUrl, result).catch((error) => {
      console.error("On-demand link publish failed:", String(error).slice(0, 200));
    })
  );
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const urlObj = new URL(request.url);
    if (urlObj.pathname === "/health") {
      const browserBindingAvailable = Boolean(env && env.BROWSER);
      return jsonResponse({
        ok: true,
        service: "azan-http-extractor",
        mode: browserBindingAvailable ? "http+cloud-browser" : "http-only-stateless",
        browser_binding_available: browserBindingAvailable,
        github_publish_configured: Boolean(env && env.GITHUB_PUBLISH_TOKEN),
        conflicts_with_github_actions: false,
      });
    }

    if (urlObj.pathname === "/extract-prestige-test") {
      if (!checkAuth(request, env, urlObj)) {
        return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
      }
      // Isolated test allowlist: only the supplied Krmzi episode for أيام مشمسة.
      // No arbitrary URLs, cache writes, or GitHub publication in this route.
      const requestedUrl = urlObj.searchParams.get("url")
        || "https://krmzi.org/episode/مسلسل-أيام-مشمسة-الحلقة-1/";
      let target;
      try {
        target = new URL(requestedUrl);
      } catch {
        return jsonResponse({ ok: false, error: "Invalid test URL" }, 400);
      }
      const approvedPath = "/episode/مسلسل-أيام-مشمسة-الحلقة-1/";
      if (target.protocol !== "https:" || target.hostname.toLowerCase() !== "krmzi.org"
          || decodeURIComponent(target.pathname) !== approvedPath
          || target.search || target.hash) {
        return jsonResponse({ ok: false, error: "This isolated test route only accepts the approved أيام مشمسة episode 1 page on krmzi.org." }, 403);
      }
      const targetUrl = target.toString();
      // The isolated Krmzi test deliberately uses HTTP-only extraction. Keep this path independent of Browser quota. Do not
      // consume Cloudflare Browser sessions while its account is rate-limited.
      const httpOnlyEnv = env ? { ...env, BROWSER: null } : env;
      const result = await extractPage(targetUrl, httpOnlyEnv);
      const pageDiagnosis = result.ok ? null : await diagnosePage(targetUrl);
      // Read the freshly extracted HLS master playlist only in this isolated test route.
      const playlistInspection = result.ok && result.direct_url && result.format === "m3u8"
        ? await inspectHlsMasterPlaylist(result.direct_url, result.referer)
        : { ok: false, skipped: true, reason: "No extracted HLS master playlist was returned." };
      // Isolated test route: deliberately skips cache and GitHub publication.
      return jsonResponse({
        ...result,
        test_build: "krmzi-player-raw-bootstrap-diagnostic-v8",
        page_diagnosis: pageDiagnosis,
        browser_fallback: "disabled-for-isolated-http-test",
        playlist_inspection: playlistInspection,
        test_mode: true,
        publication: "disabled",
        cache: "bypassed"
      }, result.ok ? 200 : 422, { "Cache-Control": "no-store" });
    }

    if (urlObj.pathname === "/diagnose") {
      if (!checkAuth(request, env, urlObj)) {
        return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
      }
      const diagnosticUrl = urlObj.searchParams.get("url") || "";
      if (!diagnosticUrl) return jsonResponse({ ok: false, error: "Missing url parameter" }, 400);
      const report = await diagnosePage(diagnosticUrl);
      return jsonResponse(report, report.ok ? 200 : 422, { "Cache-Control": "no-store" });
    }

    if (urlObj.pathname !== "/extract" && urlObj.pathname !== "/") {
      return jsonResponse({ ok: false, error: "Not found" }, 404);
    }

    if (!checkAuth(request, env, urlObj)) {
      return jsonResponse({ ok: false, error: "Unauthorized" }, 401);
    }

    let targetUrl = urlObj.searchParams.get("url") || "";
    let bypassCache = urlObj.searchParams.get("refresh") === "1";
    if (!targetUrl && request.method === "POST") {
      try {
        const body = await request.json();
        targetUrl = String(body.url || "");
        bypassCache = bypassCache || Boolean(body.refresh);
      } catch {
        return jsonResponse({ ok: false, error: "Invalid JSON body" }, 400);
      }
    }

    if (!targetUrl) {
      return jsonResponse(
        { ok: false, error: "Missing url parameter. Example: /extract?url=https://..." },
        400
      );
    }

    const normTarget = normalizeUrl(targetUrl);
    if (!normTarget) {
      return jsonResponse({ ok: false, error: "Invalid or disallowed url" }, 400);
    }

    // كاش اختياري على شبكة Cloudflare (قراءة فقط، منفصل عن GitHub)
    const cache = typeof caches !== "undefined" && caches.default ? caches.default : null;
    const cacheKey = new Request(`${urlObj.origin}/__cache__?url=${encodeURIComponent(normTarget)}`);
    if (cache && !bypassCache) {
      const hit = await cache.match(cacheKey);
      if (hit) {
        const data = await hit.json();
        scheduleLinkPublish(ctx, env, targetUrl, data);
        return jsonResponse({ ...data, cached: true }, 200, { "X-Cache": "HIT" });
      }
    }

    const result = await extractPage(normTarget, env);
    if (!result.ok) {
      return jsonResponse(result, 422, { "X-Cache": "MISS" });
    }

    // النشر إلى links.json غير متزامن مع استجابة المشغّل، ويُنفّذ عبر
    // GitHub Actions بقفل الكاتب المشترك مع الاستخراج الدوري.
    scheduleLinkPublish(ctx, env, targetUrl, result);

    const maxAge = computeCacheSeconds(result);
    if (cache && maxAge > 60) {
      const toStore = new Response(JSON.stringify(result), {
        headers: {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": `public, max-age=${maxAge}`,
        },
      });
      ctx.waitUntil(cache.put(cacheKey, toStore));
    }

    return jsonResponse({ ...result, cached: false }, 200, {
      "X-Cache": "MISS",
      "Cache-Control": maxAge > 0 ? `public, max-age=${maxAge}` : "no-store",
    });
  },
};
