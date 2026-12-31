const PBKDF2_ITERATIONS = 210000;
const SESSION_DAYS = 30;
const MAX_BODY = 256 * 1024;
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
  "Access-Control-Max-Age": "86400"
};

function response(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      ...CORS,
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff"
    }
  });
}
function fail(message, status = 400) { return response({ ok: false, error: message }, status); }
function b64url(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
function fromB64url(s) {
  const v = s.replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(v + "=".repeat((4 - v.length % 4) % 4));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
function randomToken(n = 32) {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b64url(b);
}
async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return b64url(new Uint8Array(digest));
}
async function derivePassword(password, salt) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: PBKDF2_ITERATIONS }, key, 256);
  return b64url(new Uint8Array(bits));
}
async function readBody(request) {
  const raw = await request.text();
  if (raw.length > MAX_BODY) throw new Error("حجم الطلب كبير جدًا");
  try { return JSON.parse(raw || "{}"); } catch { throw new Error("بيانات الطلب غير صالحة"); }
}
function validUsername(value) {
  return typeof value === "string" && /^[\p{L}\p{N}_.-]{3,24}$/u.test(value.trim());
}
function validEmail(value) {
  return value == null || value === "" || (typeof value === "string" && value.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value));
}
async function authUser(request, env) {
  const header = request.headers.get("Authorization") || "";
  const token = header.startsWith("Bearer ") ? header.slice(7).trim() : "";
  if (!token || token.length > 200) return null;
  const tokenHash = await sha256(token);
  const row = await env.DB.prepare(
    "SELECT users.id, users.username FROM sessions JOIN users ON users.id = sessions.user_id WHERE sessions.token_hash = ? AND sessions.expires_at > ?"
  ).bind(tokenHash, Math.floor(Date.now() / 1000)).first();
  return row || null;
}
async function checkRateLimit(request, env, action) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const key = await sha256(action + ":" + ip);
  const now = Math.floor(Date.now() / 1000);
  const row = await env.DB.prepare("SELECT attempts, window_start FROM auth_limits WHERE bucket = ?").bind(key).first();
  if (!row || now - row.window_start >= 900) {
    await env.DB.prepare("INSERT INTO auth_limits(bucket, attempts, window_start) VALUES(?, 1, ?) ON CONFLICT(bucket) DO UPDATE SET attempts=1, window_start=excluded.window_start").bind(key, now).run();
    return true;
  }
  if (row.attempts >= 8) return false;
  await env.DB.prepare("UPDATE auth_limits SET attempts = attempts + 1 WHERE bucket = ?").bind(key).run();
  return true;
}
async function issueSession(env, user) {
  const token = randomToken();
  const expires = Math.floor(Date.now() / 1000) + SESSION_DAYS * 86400;
  await env.DB.prepare("INSERT INTO sessions(token_hash, user_id, expires_at, created_at) VALUES(?, ?, ?, ?)")
    .bind(await sha256(token), user.id, expires, Math.floor(Date.now() / 1000)).run();
  return { token, expiresAt: expires, user: { id: user.id, username: user.username } };
}
async function register(request, env) {
  if (!(await checkRateLimit(request, env, "register"))) return fail("محاولات كثيرة. حاول بعد 15 دقيقة.", 429);
  const body = await readBody(request);
  const username = typeof body.username === "string" ? body.username.trim() : "";
  const email = typeof body.email === "string" ? body.email.trim().toLowerCase() : "";
  const password = typeof body.password === "string" ? body.password : "";
  if (!validUsername(username)) return fail("اسم المستخدم يجب أن يكون 3 إلى 24 حرفًا أو رقمًا، ويمكن استخدام . _ -");
  if (password.length < 8 || password.length > 128) return fail("كلمة المرور يجب أن تكون 8 أحرف على الأقل.");
  if (!validEmail(email)) return fail("البريد الإلكتروني غير صالح.");
  const id = crypto.randomUUID();
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const hash = await derivePassword(password, salt);
  try {
    await env.DB.prepare("INSERT INTO users(id, username, username_norm, email, password_hash, password_salt, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)")
      .bind(id, username, username.toLocaleLowerCase(), email || null, hash, b64url(salt), Math.floor(Date.now() / 1000)).run();
  } catch (e) {
    if (String(e).includes("UNIQUE")) return fail("اسم المستخدم مستخدم بالفعل.", 409);
    throw e;
  }
  return response(await issueSession(env, { id, username }), 201);
}
async function login(request, env) {
  if (!(await checkRateLimit(request, env, "login"))) return fail("محاولات كثيرة. حاول بعد 15 دقيقة.", 429);
  const body = await readBody(request);
  const username = typeof body.username === "string" ? body.username.trim() : "";
  const password = typeof body.password === "string" ? body.password : "";
  if (!username || !password) return fail("أدخل اسم المستخدم وكلمة المرور.");
  const user = await env.DB.prepare("SELECT id, username, password_hash, password_salt FROM users WHERE username_norm = ?")
    .bind(username.toLocaleLowerCase()).first();
  if (!user) return fail("اسم المستخدم أو كلمة المرور غير صحيحة.", 401);
  const actual = await derivePassword(password, fromB64url(user.password_salt));
  if (actual !== user.password_hash) return fail("اسم المستخدم أو كلمة المرور غير صحيحة.", 401);
  return response(await issueSession(env, user));
}
async function syncData(request, env, user) {
  if (request.method === "GET") {
    const row = await env.DB.prepare("SELECT settings_json, watched_json, updated_at FROM user_data WHERE user_id = ?").bind(user.id).first();
    return response({ ok: true, settings: row ? JSON.parse(row.settings_json) : null, watched: row ? JSON.parse(row.watched_json) : null, updatedAt: row?.updated_at || null });
  }
  const body = await readBody(request);
  const settings = body.settings == null ? {} : body.settings;
  const watched = body.watched == null ? {} : body.watched;
  const settingsJson = JSON.stringify(settings);
  const watchedJson = JSON.stringify(watched);
  if (settingsJson.length + watchedJson.length > MAX_BODY) return fail("بيانات المزامنة أكبر من الحد المسموح.", 413);
  const now = Math.floor(Date.now() / 1000);
  await env.DB.prepare("INSERT INTO user_data(user_id, settings_json, watched_json, updated_at) VALUES(?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET settings_json=excluded.settings_json, watched_json=excluded.watched_json, updated_at=excluded.updated_at")
    .bind(user.id, settingsJson, watchedJson, now).run();
  return response({ ok: true, updatedAt: now });
}
export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const url = new URL(request.url);
    try {
      if (url.pathname === "/health" && request.method === "GET") return response({ ok: true, service: "azan-users-api" });
      if (url.pathname === "/register" && request.method === "POST") return await register(request, env);
      if (url.pathname === "/login" && request.method === "POST") return await login(request, env);
      if (url.pathname === "/logout" && request.method === "POST") {
        const user = await authUser(request, env);
        if (!user) return fail("انتهت الجلسة. سجّل الدخول مجددًا.", 401);
        const token = (request.headers.get("Authorization") || "").slice(7).trim();
        await env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(token)).run();
        return response({ ok: true });
      }
      if (url.pathname === "/sync" && (request.method === "GET" || request.method === "PUT")) {
        const user = await authUser(request, env);
        if (!user) return fail("يلزم تسجيل الدخول.", 401);
        return await syncData(request, env, user);
      }
      return fail("المسار غير موجود.", 404);
    } catch (error) {
      return fail(error?.message || "حدث خطأ في الخادم.", 500);
    }
  }
};
