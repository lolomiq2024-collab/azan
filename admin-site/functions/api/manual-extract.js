const OWNER = "lolomiq2024-collab";
const REPO = "azan";
const WORKFLOW_BRANCH = "manual-tmdb-episode-extractor-preview";
const WORKFLOW = "sync-episodes-manual-tmdb.yml";

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }
  });
}

export async function onRequest({ request, env }) {
  if (request.method === "OPTIONS") return new Response(null, { status: 204 });
  if (request.method !== "POST") return json({ error: "الطريقة غير مدعومة." }, 405);
  if (!env.ADMIN_PASSWORD || !env.GITHUB_TOKEN) {
    return json({ error: "الخدمة غير مكتملة الإعداد في Cloudflare." }, 503);
  }
  if (request.headers.get("Authorization") !== "Bearer " + env.ADMIN_PASSWORD) {
    return json({ error: "كلمة المرور غير صحيحة أو انتهت الجلسة." }, 401);
  }

  try {
    const input = await request.json();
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

    const endpoint = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/dispatches`;
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Authorization": "Bearer " + env.GITHUB_TOKEN,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "azan-admin-panel/1.0"
      },
      body: JSON.stringify({
        ref: WORKFLOW_BRANCH,
        inputs: {
          tmdb_id: match[1],
          series_url: seriesUrl,
          series_title: seriesTitle,
          write_changes: "false"
        }
      })
    });

    if (!response.ok) {
      const details = await response.text();
      return json({
        error: "تعذر تشغيل المعاينة على GitHub Actions.",
        githubStatus: response.status,
        details: details.slice(0, 1200)
      }, 502);
    }

    return json({
      ok: true,
      tmdb: match[1],
      branch: WORKFLOW_BRANCH,
      writeChanges: false,
      message: "تم إرسال طلب المعاينة فقط. لم تُحفظ الحلقات أو بيانات التطبيق."
    });
  } catch (error) {
    return json({ error: error.message || "حدث خطأ غير متوقع." }, 500);
  }
}
