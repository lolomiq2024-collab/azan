const OWNER = "lolomiq2024-collab";
const REPO = "azan";
const WORKFLOW_BRANCH = "manual-tmdb-episode-extractor-preview";
const APP_BRANCH = "cloudflare-preview";
const WORKFLOW = "sync-episodes-manual-tmdb.yml";
const WORKFLOW_PATH = ".github/workflows/" + WORKFLOW;

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }
  });
}

function githubHeaders(env) {
  return {
    "Authorization": "Bearer " + env.GITHUB_TOKEN,
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "Content-Type": "application/json",
    "User-Agent": "azan-admin-panel/1.0"
  };
}

async function github(env, path, options = {}) {
  const response = await fetch("https://api.github.com" + path, {
    ...options,
    headers: { ...githubHeaders(env), ...(options.headers || {}) }
  });
  const raw = await response.text();
  let data = {};
  try { data = raw ? JSON.parse(raw) : {}; } catch {}
  if (!response.ok) {
    const error = new Error(data.message || "GitHub API HTTP " + response.status);
    error.status = response.status;
    throw error;
  }
  return data;
}

function decodeBase64Utf8(value) {
  const binary = atob(String(value || "").replace(/\s/g, ""));
  const bytes = Uint8Array.from(binary, char => char.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

async function readBranchFile(env, path, branch = WORKFLOW_BRANCH) {
  const query = "?ref=" + encodeURIComponent(branch);
  const file = await github(env, "/repos/" + OWNER + "/" + REPO + "/contents/" + path.split("/").map(encodeURIComponent).join("/") + query);
  if (file.encoding !== "base64" || !file.content || !file.sha) throw new Error("الملف المطلوب غير متاح على الفرع المستقل.");
  return { sha: file.sha, data: JSON.parse(decodeBase64Utf8(file.content)) };
}

async function readBranchJson(env, path) {
  return (await readBranchFile(env, path)).data;
}

function encodeBase64Utf8(value) {
  const bytes = new TextEncoder().encode(value);
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

async function writeBranchJson(env, path, value, sha, message, branch = WORKFLOW_BRANCH) {
  const endpoint = "/repos/" + OWNER + "/" + REPO + "/contents/" + path.split("/").map(encodeURIComponent).join("/");
  const result = await github(env, endpoint, {
    method: "PUT",
    body: JSON.stringify({
      message,
      content: encodeBase64Utf8(JSON.stringify(value, null, 2) + "\n"),
      sha,
      branch
    })
  });
  return result.commit && result.commit.sha;
}

async function writeAppFilesAtomic(env, updates, message) {
  const ref = await github(env, "/repos/" + OWNER + "/" + REPO + "/git/ref/heads/" + APP_BRANCH);
  const parentSha = ref.object.sha;
  const parent = await github(env, "/repos/" + OWNER + "/" + REPO + "/git/commits/" + parentSha);
  const entries = [];
  for (const [path, value] of Object.entries(updates)) {
    const blob = await github(env, "/repos/" + OWNER + "/" + REPO + "/git/blobs", {
      method: "POST",
      body: JSON.stringify({ content: JSON.stringify(value, null, 2) + "\n", encoding: "utf-8" })
    });
    entries.push({ path, mode: "100644", type: "blob", sha: blob.sha });
  }
  const tree = await github(env, "/repos/" + OWNER + "/" + REPO + "/git/trees", {
    method: "POST",
    body: JSON.stringify({ base_tree: parent.tree.sha, tree: entries })
  });
  const commit = await github(env, "/repos/" + OWNER + "/" + REPO + "/git/commits", {
    method: "POST",
    body: JSON.stringify({ message, tree: tree.sha, parents: [parentSha] })
  });
  await github(env, "/repos/" + OWNER + "/" + REPO + "/git/refs/heads/" + APP_BRANCH, {
    method: "PATCH",
    body: JSON.stringify({ sha: commit.sha, force: false })
  });
  return commit.sha;
}

async function fetchTmdbSeasonMap(tmdb) {
  const headers = {
    "User-Agent": "Mozilla/5.0 (compatible; AzanAdmin/1.0)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.8"
  };
  const base = "https://www.themoviedb.org/tv/" + encodeURIComponent(tmdb);
  const mainResponse = await fetch(base + "?language=en-US", { headers });
  if (!mainResponse.ok) throw new Error("تعذر قراءة مواسم TMDB (HTTP " + mainResponse.status + ").");
  const mainHtml = await mainResponse.text();
  // TMDB may include the title slug between the numeric ID and /season/.
  // Normalize escaped separators before extracting season links.
  const normalizedHtml = mainHtml
    .replace(/\\\\\//g, "/")
    .replace(/&#x2f;|&#47;|&sol;/gi, "/")
    .replace(/%2f/gi, "/");
  const seasonPattern = new RegExp("/tv/" + tmdb + "(?:-[^/\\\"'?# ]*)?/season/(\\d+)", "gi");
  const seasonNumbers = new Set();
  let match;
  while ((match = seasonPattern.exec(normalizedHtml))) {
    const n = Number(match[1]);
    if (Number.isInteger(n) && n > 0) seasonNumbers.add(n);
  }
  const ldMatch = normalizedHtml.match(/["']?(?:numberOfSeasons|number_of_seasons)["']?\s*:\s*(\d+)/i);
  if (!seasonNumbers.size) {
    const seasonNumberPattern = /["']?season_number["']?\s*:\s*(\d+)/gi;
    let seasonMatch;
    while ((seasonMatch = seasonNumberPattern.exec(normalizedHtml))) {
      const n = Number(seasonMatch[1]);
      if (Number.isInteger(n) && n > 0) seasonNumbers.add(n);
    }
  }
  // TMDB may render only the currently selected season and omit its
  // declared season count from the HTML. Treat the highest verified regular
  // season number as a lower bound, then fetch every regular season from 1..N.
  // This keeps the season map complete without hardcoding a show or source site.
  const declaredSeasonCount = ldMatch ? Number(ldMatch[1]) : 0;
  const highestObservedSeason = seasonNumbers.size ? Math.max(...seasonNumbers) : 0;
  const seasonCountUpperBound = Math.max(
    Number.isInteger(declaredSeasonCount) && declaredSeasonCount > 0 && declaredSeasonCount <= 100 ? declaredSeasonCount : 0,
    highestObservedSeason
  );
  if (seasonCountUpperBound > 0 && seasonCountUpperBound <= 100) {
    for (let n = 1; n <= seasonCountUpperBound; n++) seasonNumbers.add(n);
  }
  if (!seasonNumbers.size) throw new Error("لم نتمكن من تحديد مواسم هذا المسلسل من TMDB.");
  const result = {};
  for (const seasonNumber of [...seasonNumbers].sort((a, b) => a - b)) {
    const url = base + "/season/" + seasonNumber + "?language=en-US";
    const response = await fetch(url, { headers });
    if (!response.ok) throw new Error("تعذر قراءة الموسم " + seasonNumber + " من TMDB (HTTP " + response.status + ").");
    const html = await response.text();
    // TMDB episode links can also contain the title slug after the numeric ID.
    // Normalize encoded/escaped separators just as on the series page.
    const normalizedSeasonHtml = html
      .replace(/\\\\\//g, "/")
      .replace(/&#x2f;|&#47;|&sol;/gi, "/")
      .replace(/%2f/gi, "/");
    const episodePattern = new RegExp("/tv/" + tmdb + "(?:-[^/\\\"'?# ]*)?/season/" + seasonNumber + "/episode/(\\d+)", "gi");
    const episodes = new Set();
    let episodeMatch;
    while ((episodeMatch = episodePattern.exec(normalizedSeasonHtml))) {
      const n = Number(episodeMatch[1]);
      if (Number.isInteger(n) && n > 0) episodes.add(n);
    }
    if (!episodes.size) {
      const jsonEpisodePattern = /"episode_number"\s*:\s*(\d+)/g;
      while ((episodeMatch = jsonEpisodePattern.exec(html))) {
        const n = Number(episodeMatch[1]);
        if (Number.isInteger(n) && n > 0) episodes.add(n);
      }
    }
    if (!episodes.size) {
      throw new Error("لم نتمكن من التحقق من عدد حلقات الموسم " + seasonNumber + " على TMDB؛ أوقفنا المعاينة لتجنب ترقيم خاطئ.");
    }
    const maxEpisode = Math.max(...episodes);
    if (episodes.size !== maxEpisode) {
      throw new Error("ترقيم حلقات الموسم " + seasonNumber + " غير متصل في بيانات TMDB؛ أوقفنا المعاينة الآمنة.");
    }
    result[String(seasonNumber)] = maxEpisode;
  }
  return result;
}

async function dispatch(env, input) {
  const endpoint = "/repos/" + OWNER + "/" + REPO + "/actions/workflows/" + WORKFLOW + "/dispatches";
  const requestedAt = new Date().toISOString();
  await github(env, endpoint, {
    method: "POST",
    body: JSON.stringify({
      ref: WORKFLOW_BRANCH,
      inputs: {
        tmdb_id: String(input.tmdb_id),
        series_url: String(input.series_url || ""),
        series_title: String(input.series_title || ""),
        season_map: JSON.stringify(input.season_map || {}),
        write_changes: input.write_changes ? "true" : "false"
      }
    })
  });
  return requestedAt;
}

async function findRun(env, tmdb, since, phase) {
  const endpoint = "/repos/" + OWNER + "/" + REPO + "/actions/workflows/" + WORKFLOW + "/runs?branch=" +
    encodeURIComponent(WORKFLOW_BRANCH) + "&event=workflow_dispatch&per_page=50";
  const data = await github(env, endpoint);
  const threshold = Date.parse(since) - 15000;
  if (!Number.isFinite(threshold)) throw new Error("مرجع وقت الطلب غير صالح.");
  const phaseWord = phase === "save" ? "save" : "preview";
  const candidates = (data.workflow_runs || []).filter(run => {
    if (run.path !== WORKFLOW_PATH || run.event !== "workflow_dispatch") return false;
    if (Date.parse(run.created_at || "") < threshold) return false;
    const title = String(run.display_title || "").toLowerCase();
    // بعض إصدارات GitHub لا تعرض run-name في display_title؛ نستخدمه إن توفر،
    // وإلا نعتمد على الفرع ووقت الطلب ثم نتحقق من تقرير TMDB ذي run ID.
    const hasNumericTmdbTag = /tmdb\s+\d+/i.test(title);
    return !hasNumericTmdbTag || (title.includes("tmdb " + tmdb) && title.includes(phaseWord));
  }).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return candidates[0] || null;
}

async function status(env, url) {
  const tmdb = String(url.searchParams.get("tmdb") || "");
  const since = String(url.searchParams.get("since") || "");
  if (!/^\d+$/.test(tmdb) || !since) {
    return json({ error: "بيانات متابعة عملية الاستخراج غير مكتملة." }, 400);
  }
  const run = await findRun(env, tmdb, since, "preview");
  if (!run) return json({ state: "waiting", message: "بانتظار بدء GitHub Actions..." });
  if (run.status !== "completed") {
    return json({ state: run.status || "queued", runId: run.id, message: "جارٍ استخراج الحلقات..." });
  }
  if (run.conclusion !== "success") {
    return json({ state: "failed", runId: run.id, conclusion: run.conclusion, message: "فشلت عملية الاستخراج. لم يتم حفظ الحلقات." });
  }
  try {
    const report = await readBranchJson(env, ".manual-previews/" + tmdb + "-" + run.id + ".json");
    if (String(report.tmdb_id) !== tmdb || report.write_changes !== false || !Array.isArray(report.new_episodes)) {
      throw new Error("ملف المعاينة لا يطابق طلب TMDB أو ليس تقرير معاينة آمن.");
    }
    return json({ state: "completed", runId: run.id, conclusion: "success", report });
  } catch (error) {
    if (error.status === 404) return json({ state: "waiting", message: "يتم تجهيز ملف المعاينة..." });
    throw error;
  }
}

async function approve(env, input) {
  const tmdb = String(input.tmdb || "");
  const runId = Number(input.runId);
  if (!/^\d+$/.test(tmdb) || !Number.isSafeInteger(runId) || runId <= 0) {
    return json({ error: "معرّف المعاينة غير صالح." }, 400);
  }
  const run = await github(env, "/repos/" + OWNER + "/" + REPO + "/actions/runs/" + runId);
  if (run.path !== WORKFLOW_PATH || run.event !== "workflow_dispatch" ||
      run.head_branch !== WORKFLOW_BRANCH || run.status !== "completed" ||
      run.conclusion !== "success") {
    return json({ error: "المعاينة غير مكتملة أو لا تخص الفرع المستقل." }, 409);
  }

  const report = await readBranchJson(env, ".manual-previews/" + tmdb + "-" + runId + ".json");
  const episodes = report.new_episodes;
  if (String(report.tmdb_id) !== tmdb || report.write_changes !== false ||
      !report.title || !report.source_url || !report.season_map ||
      typeof report.season_map !== "object" || !Array.isArray(episodes) ||
      episodes.length === 0 || Number(report.new_episode_count) !== episodes.length) {
    return json({ error: "تعذر التحقق من تقرير المعاينة أو لا توجد حلقات جديدة للاعتماد." }, 409);
  }

  const seenNumbers = new Set();
  for (const episode of episodes) {
    const number = Number(episode.episode_number);
    const seasonNumber = Number(episode.season_number);
    const key = seasonNumber + ":" + number;
    if (!Number.isInteger(seasonNumber) || seasonNumber <= 0 ||
        !Number.isInteger(number) || number <= 0 || seenNumbers.has(key) ||
        !/^https?:\/\//i.test(String(episode.page_url || ""))) {
      return json({ error: "تقرير المعاينة يحتوي على حلقة مكررة أو بيانات غير صالحة." }, 409);
    }
    seenNumbers.add(key);
  }

  const item = input.item || {};
  if (String(item.tmdb) !== tmdb || !item.title || !item.poster || !item.url || !item.section || !["continuous", "once"].includes(item.syncMode)) {
    return json({ error: "بيانات العمل والقسم وخيار المزامنة غير مكتملة؛ أعد المعاينة." }, 400);
  }
  const [listFile, metaFile, sectionsFile] = await Promise.all([
    readBranchFile(env, "channels/series_list.json", APP_BRANCH),
    readBranchFile(env, "channels/series_meta.json", APP_BRANCH),
    readBranchFile(env, "channels/series_sections.json", APP_BRANCH)
  ]);
  const list = listFile.data;
  const meta = metaFile.data;
  const sections = sectionsFile.data;
  if (!Array.isArray(list)) return json({ error: "قائمة المسلسلات على الفرع المستقل غير صالحة." }, 500);
  if (!sections || !Array.isArray(sections.sections) || !sections.sections.some(section => section.id === item.section)) {
    return json({ error: "اختر قسماً صحيحاً للمسلسل قبل اعتماد الحلقات." }, 400);
  }
  const originalCount = list.length;
  const matches = list.filter(item => String(item.tmdb || "").trim() === tmdb);
  if (matches.length > 1) return json({ error: "يوجد أكثر من سجل للمسلسل نفسه؛ أوقفنا الحفظ الآمن." }, 409);

  if (!matches.length) {
    const grouped = new Map(
      Object.keys(report.season_map).map(key => [Number(key), []])
    );
    for (const episode of episodes) {
      const seasonNumber = Number(episode.season_number);
      if (!grouped.has(seasonNumber)) grouped.set(seasonNumber, []);
      const cleanEpisode = { ...episode };
      delete cleanEpisode.season_number;
      delete cleanEpisode.source_episode_number;
      delete cleanEpisode.is_existing;
      grouped.get(seasonNumber).push(cleanEpisode);
    }
    list.push({
      series_id: tmdb,
      title: report.title,
      tmdb: Number(tmdb),
      type: "tv",
      series_page_url: report.source_url,
      poster: item.poster,
      description: item.overview || "",
      sync_episodes: item.syncMode === "continuous",
      sync_mode: item.syncMode,
      sync_done: false,
      seasons: [...grouped.entries()].sort((a,b)=>a[0]-b[0]).map(([season_number, seasonEpisodes]) => ({
        season_number,
        episodes: seasonEpisodes.sort((a,b)=>a.episode_number-b.episode_number)
      }))
    });
    meta["tv:" + tmdb] = { genres: item.genres || "", overview: item.overview || "", poster: item.poster, rating: item.rating || "", runtime: 0, seasons: Number(item.seasonCount) || Object.keys(report.season_map).length || 1, title: item.title, year: String(item.year || "") };
    if (!sections || !Array.isArray(sections.sections) || !sections.items || !sections.sections.some(section => section.id === item.section)) return json({ error: "ملف أقسام المسلسلات غير صالح أو القسم المختار غير موجود." }, 409);
    sections.items[tmdb] = item.section;
  } else {
    sections.items[tmdb] = item.section;
    if (!matches.length) return json({ error: "لم يعد سجل المسلسل الموجود في المعاينة متاحاً؛ أعد المعاينة." }, 409);
    const series = matches[0];
    if (series.type !== "tv" || !Array.isArray(series.seasons)) {
      return json({ error: "سجل TMDB المحدد ليس مسلسلاً صالحاً للحفظ." }, 409);
    }
    const grouped = new Map();
    for (const episode of episodes) {
      const seasonNumber = Number(episode.season_number);
      if (!grouped.has(seasonNumber)) grouped.set(seasonNumber, []);
      grouped.get(seasonNumber).push(episode);
    }
    for (const [seasonNumber, seasonEpisodes] of grouped) {
      let season = series.seasons.find(item => Number(item.season_number) === seasonNumber);
      if (!season) {
        season = { season_number: seasonNumber, episodes: [] };
        series.seasons.push(season);
      }
      if (!Array.isArray(season.episodes)) {
        return json({ error: "قائمة حلقات الموسم " + seasonNumber + " غير صالحة." }, 409);
      }
      const existingNumbers = new Set(season.episodes.map(ep => Number(ep.episode_number)));
      if (seasonEpisodes.some(ep => existingNumbers.has(Number(ep.episode_number)))) {
        return json({ error: "تغيرت بيانات الموسم " + seasonNumber + " منذ المعاينة وظهرت أرقام مكررة؛ أعد المعاينة." }, 409);
      }
      season.episodes.push(...seasonEpisodes.map(ep => {
        const clean = { ...ep };
        delete clean.season_number;
        delete clean.source_episode_number;
        delete clean.is_existing;
        return clean;
      }));
      season.episodes.sort((a, b) => Number(a.episode_number) - Number(b.episode_number));
    }
    series.seasons.sort((a,b)=>Number(a.season_number)-Number(b.season_number));
  }

  // مطابق لفحص schema الذي يستخدمه المستخرج قبل حفظ series_list.json.
  if (list.length < originalCount) return json({ error: "فشل فحص سلامة القائمة؛ أوقفنا الحفظ." }, 409);
  for (const item of list) {
    if (!item || typeof item !== "object" || !item.title) {
      return json({ error: "يوجد سجل مسلسل تالف؛ أوقفنا الحفظ الآمن." }, 409);
    }
    if (item.type === "tv") {
      if (!Array.isArray(item.seasons)) return json({ error: "سجل مسلسل بلا قائمة مواسم صالحة." }, 409);
      for (const season of item.seasons) {
        if (!Array.isArray(season.episodes)) return json({ error: "قائمة حلقات موسم غير صالحة." }, 409);
        for (const episode of season.episodes) {
          if (!Number.isInteger(episode.episode_number) || typeof episode.page_url !== "string" || !episode.page_url.startsWith("http")) {
            return json({ error: "فشل فحص بيانات الحلقات قبل الحفظ." }, 409);
          }
        }
      }
    }
  }

  if (!meta || typeof meta !== "object" || !sections || !Array.isArray(sections.sections) || !sections.items) return json({ error: "ملفات بيانات المسلسلات أو الأقسام غير صالحة؛ أوقفنا الحفظ." }, 409);
  const commit = await writeAppFilesAtomic(env, {
    "channels/series_list.json": list,
    "channels/series_meta.json": meta,
    "channels/series_sections.json": sections
  }, "Add approved manual episodes for TMDB " + tmdb + " from admin panel");
  return json({
    ok: true,
    tmdb,
    episodesAdded: episodes.length,
    commit,
    branch: APP_BRANCH,
    message: "تم اعتماد الحلقات وإضافتها إلى بيانات التطبيق على cloudflare-preview."
  });
}

export async function onRequest({ request, env }) {
  if (request.method === "OPTIONS") return new Response(null, { status: 204 });
  if (!env.ADMIN_PASSWORD || !env.GITHUB_TOKEN) {
    return json({ error: "الخدمة غير مكتملة الإعداد في Cloudflare." }, 503);
  }
  if (request.headers.get("Authorization") !== "Bearer " + env.ADMIN_PASSWORD) {
    return json({ error: "كلمة المرور غير صحيحة أو انتهت الجلسة." }, 401);
  }

  try {
    const url = new URL(request.url);
    if (request.method === "GET") return await status(env, url);
    if (request.method !== "POST") return json({ error: "الطريقة غير مدعومة." }, 405);

    const input = await request.json();
    if (input.action === "approve") return await approve(env, input);

    let tmdbUrl;
    try { tmdbUrl = new URL(String(input.tmdbUrl || "")); }
    catch { return json({ error: "أدخل رابط TMDB صالحاً للمسلسل." }, 400); }
    if (!["www.themoviedb.org", "themoviedb.org"].includes(tmdbUrl.hostname)) {
      return json({ error: "يجب أن يكون الرابط من موقع themoviedb.org." }, 400);
    }
    const match = tmdbUrl.pathname.match(/^\/tv\/(\d+)(?:-|$)/);
    if (!match) return json({ error: "رابط TMDB يجب أن يكون صفحة مسلسل بصيغة /tv/رقم." }, 400);

    const seriesUrl = String(input.seriesUrl || "").trim();
    const seriesTitle = String(input.seriesTitle || "").trim();
    if (!/^https?:\/\//i.test(seriesUrl) || !seriesTitle) {
      return json({ error: "رابط المصدر واسم المسلسل مطلوبان." }, 400);
    }
    const seasonMap = await fetchTmdbSeasonMap(match[1]);
    const requestedAt = await dispatch(env, {
      tmdb_id: match[1],
      series_url: seriesUrl,
      series_title: seriesTitle,
      season_map: seasonMap,
      write_changes: false
    });
    return json({
      ok: true,
      tmdb: match[1],
      requestedAt,
      phase: "preview",
      branch: WORKFLOW_BRANCH,
      writeChanges: false,
      message: "بدأت معاينة الاستخراج. لم يتم حفظ أي حلقات."
    });
  } catch (error) {
    return json({ error: error.message || "حدث خطأ غير متوقع." }, error.status === 404 ? 404 : 502);
  }
}
