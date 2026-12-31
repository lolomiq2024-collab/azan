const SESSION_DAYS = 30;
const PBKDF2_ITERATIONS = 310000;
const MAX_BODY = 1024 * 1024;

function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type,Authorization",
    "Access-Control-Max-Age": "86400",
    "Vary": "Origin"
  };
}
function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...corsHeaders(), "Cache-Control": "no-store" }
  });
}
function b64(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
function unb64(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return Uint8Array.from(atob(s), c => c.charCodeAt(0));
}
async function sha256(value) {
  return b64(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
}
async function passwordHash(password, salt) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: unb64(salt), iterations: PBKDF2_ITERATIONS }, key, 256);
  return b64(bits);
}
function randomToken(bytes = 32) {
  const a = new Uint8Array(bytes); crypto.getRandomValues(a); return b64(a);
}
function validUsername(s) { return typeof s === "string" && /^[a-zA-Z0-9_]{3,24}$/.test(s); }
function validPassword(s) { return typeof s === "string" && s.length >= 8 && s.length <= 128; }
async function bodyJson(request) {
  const len = Number(request.headers.get("content-length") || 0);
  if (len > MAX_BODY) throw new Error("BODY_TOO_LARGE");
  const text = await request.text();
  if (text.length > MAX_BODY) throw new Error("BODY_TOO_LARGE");
  return JSON.parse(text || "{}");
}
async function createSession(env, userId) {
  const token = randomToken();
  const now = Math.floor(Date.now() / 1000);
  await env.DB.prepare("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)")
    .bind(await sha256(token), userId, now, now + SESSION_DAYS * 86400).run();
  return token;
}
async function getUser(request, env) {
  const auth = request.headers.get("Authorization") || "";
  if (!auth.startsWith("Bearer ")) return null;
  const token = auth.slice(7).trim();
  if (!token || token.length > 200) return null;
  const hash = await sha256(token);
  const now = Math.floor(Date.now() / 1000);
  const row = await env.DB.prepare(
    "SELECT u.id,u.username,s.token_hash FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?"
  ).bind(hash, now).first();
  return row ? { ...row, tokenHash: hash } : null;
}
async function handle(request, env) {
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: corsHeaders() });
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  if (path === "/health" && request.method === "GET") return json({ ok: true, service: "azan-users" });

  if (path === "/api/register" && request.method === "POST") {
    let data;
    try { data = await bodyJson(request); } catch { return json({ error: "بيانات الطلب غير صالحة." }, 400); }
    const username = String(data.username || "").trim();
    const usernameNorm = username.toLowerCase();
    const password = data.password;
    const email = data.email == null ? "" : String(data.email).trim();
    if (!validUsername(username)) return json({ error: "اسم المستخدم يجب أن يكون 3-24 حرفًا أو رقمًا أو _." }, 400);
    if (!validPassword(password)) return json({ error: "كلمة المرور يجب ألا تقل عن 8 أحرف." }, 400);
    if (email && (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))) return json({ error: "البريد الإلكتروني غير صالح." }, 400);
    const exists = await env.DB.prepare("SELECT id FROM users WHERE username_norm=?").bind(usernameNorm).first();
    if (exists) return json({ error: "اسم المستخدم مستخدم بالفعل." }, 409);
    const id = randomToken(18), salt = randomToken(16);
    const hash = await passwordHash(password, salt);
    const now = Math.floor(Date.now() / 1000);
    try {
      await env.DB.prepare("INSERT INTO users(id,username,username_norm,email,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?,?)")
        .bind(id, username, usernameNorm, email || null, salt, hash, now).run();
    } catch (e) {
      return json({ error: "تعذر إنشاء الحساب؛ ربما اسم المستخدم مستخدم بالفعل." }, 409);
    }
    const token = await createSession(env, id);
    return json({ token, username, expiresIn: SESSION_DAYS * 86400 }, 201);
  }

  if (path === "/api/login" && request.method === "POST") {
    let data;
    try { data = await bodyJson(request); } catch { return json({ error: "بيانات الطلب غير صالحة." }, 400); }
    const usernameNorm = String(data.username || "").trim().toLowerCase();
    const password = data.password;
    if (!usernameNorm || typeof password !== "string" || password.length > 128) return json({ error: "اسم المستخدم أو كلمة المرور غير صحيحة." }, 401);
    const row = await env.DB.prepare("SELECT id,username,password_salt,password_hash FROM users WHERE username_norm=?").bind(usernameNorm).first();
    if (!row) return json({ error: "اسم المستخدم أو كلمة المرور غير صحيحة." }, 401);
    const candidate = await passwordHash(password, row.password_salt);
    if (candidate !== row.password_hash) return json({ error: "اسم المستخدم أو كلمة المرور غير صحيحة." }, 401);
    const token = await createSession(env, row.id);
    return json({ token, username: row.username, expiresIn: SESSION_DAYS * 86400 });
  }

  if (path === "/api/data" && request.method === "GET") {
    const user = await getUser(request, env);
    if (!user) return json({ error: "انتهت الجلسة؛ سجّل الدخول مجددًا." }, 401);
    const row = await env.DB.prepare("SELECT settings_json,watched_json,updated_at FROM user_data WHERE user_id=?").bind(user.id).first();
    return json({
      username: user.username,
      data: row ? {
        settings: safeObject(row.settings_json),
        watched: safeObject(row.watched_json),
        updatedAt: row.updated_at
      } : null
    });
  }

  if (path === "/api/data" && request.method === "PUT") {
    const user = await getUser(request, env);
    if (!user) return json({ error: "انتهت الجلسة؛ سجّل الدخول مجددًا." }, 401);
    let data;
    try { data = await bodyJson(request); } catch { return json({ error: "بيانات المزامنة غير صالحة." }, 400); }
    if (!isPlainObject(data.settings) || !isPlainObject(data.watched)) return json({ error: "صيغة بيانات المزامنة غير صالحة." }, 400);
    const settings = JSON.stringify(data.settings);
    const watched = JSON.stringify(data.watched);
    if (settings.length + watched.length > 900000) return json({ error: "حجم البيانات أكبر من المسموح." }, 413);
    const now = Math.floor(Date.now() / 1000);
    await env.DB.prepare(
      "INSERT INTO user_data(user_id,settings_json,watched_json,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET settings_json=excluded.settings_json,watched_json=excluded.watched_json,updated_at=excluded.updated_at"
    ).bind(user.id, settings, watched, now).run();
    return json({ ok: true, updatedAt: now });
  }

  if (path === "/api/logout" && request.method === "POST") {
    const user = await getUser(request, env);
    if (user) await env.DB.prepare("DELETE FROM sessions WHERE token_hash=?").bind(user.tokenHash).run();
    return json({ ok: true });
  }
  return json({ error: "المسار غير موجود." }, 404);
}
function safeObject(value) {
  try { const x = JSON.parse(value || "{}"); return isPlainObject(x) ? x : {}; } catch { return {}; }
}
function isPlainObject(value) { return !!value && typeof value === "object" && !Array.isArray(value); }

export default {
  async fetch(request, env) {
    try { return await handle(request, env); }
    catch (error) {
      return json({ error: "حدث خطأ في الخادم." }, 500);
    }
  }
};
