const OWNER = "lolomiq2024-collab";
const REPO = "azan";
const WORKFLOW_BRANCH = "manual-tmdb-episode-extractor-preview";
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

async function readBranchJson(env, path) {
  const query = "?ref=" + encodeURIComponent(WORKFLOW_BRANCH);
  const file = await github(env, "/repos/" + OWNER + "/" + REPO + "/contents/" + path.split("/").map(encodeURIComponent).join("/") + query);
  if (file.encoding !== "base64" || !file.content) throw new Error("ملف المعاينة غير متاح أو بترميز غير مدعوم.");
  return JSON.parse(decodeBase64Utf8(file.content));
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
        season_number: String(input.season_number || ""),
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
    return !title.includes("tmdb ") || (title.includes("tmdb " + tmdb) && title.includes(phaseWord));
  }).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return candidates[0] || null;
}

async function status(env, url) {
  const tmdb = String(url.searchParams.get("tmdb") || "");
  const since = String(url.searchParams.get("since") || "");
  const phase = String(url.searchParams.get("phase") || "preview");
  if (!/^\d+$/.test(tmdb) || !since || !["preview", "save"].includes(phase)) {
    return json({ error: "بيانات متابعة عملية الاستخراج غير مكتملة." }, 400);
  }
  const run = await findRun(env, tmdb, since, phase);
  if (!run) return json({ state: "waiting", message: "بانتظار بدء GitHub Actions..." });
  if (run.status !== "completed") {
    return json({ state: run.status || "queued", runId: run.id, message: "جارٍ استخراج الحلقات..." });
  }
  if (run.conclusion !== "success") {
    return json({ state: "failed", runId: run.id, conclusion: run.conclusion, message: "فشلت عملية الاستخراج. لم يتم حفظ الحلقات." });
  }
  if (phase === "save") {
    return json({ state: "completed", runId: run.id, conclusion: "success", message: "اكتمل الحفظ على الفرع المستقل." });
  }
  const reportPath = ".manual-previews/" + tmdb + "-" + run.id + ".json";
  const report = await readBranchJson(env, reportPath);
  if (String(report.tmdb_id) !== tmdb || report.write_changes !== false || !Array.isArray(report.new_episodes)) {
    throw new Error("ملف المعاينة لا يطابق طلب TMDB أو ليس تقرير معاينة آمن.");
  }
  return json({ state: "completed", runId: run.id, conclusion: "success", report });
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
    return json({ error: "المعاينة غير مكتملة أو لا تخص هذا المسلسل على الفرع المستقل." }, 409);
  }
  const report = await readBranchJson(env, ".manual-previews/" + tmdb + "-" + runId + ".json");
  if (String(report.tmdb_id) !== tmdb || report.write_changes !== false ||
      !report.title || !report.source_url || !Array.isArray(report.new_episodes)) {
    return json({ error: "تعذر التحقق من تقرير المعاينة؛ لم يتم إرسال طلب الحفظ." }, 409);
  }
  const requestedAt = await dispatch(env, {
    tmdb_id: tmdb,
    series_url: report.source_url,
    series_title: report.title,
    season_number: report.season_number,
    write_changes: true
  });
  return json({
    ok: true,
    tmdb,
    requestedAt,
    phase: "save",
    branch: WORKFLOW_BRANCH,
    message: "تم إرسال طلب الاعتماد والحفظ إلى الفرع المستقل فقط."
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
    const requestedAt = await dispatch(env, {
      tmdb_id: match[1],
      series_url: seriesUrl,
      series_title: seriesTitle,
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
