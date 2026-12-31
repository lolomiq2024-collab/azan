// Account API with D1-backed registration, session self-checks, and compatible password hashing.
const SESSION_SECONDS = 60 * 60 * 24 * 30;
// Cloudflare Workers WebCrypto supports PBKDF2 iteration counts up to 100,000.
const PBKDF2_ITERATIONS = 100000;
// Keep compatibility with accounts created by the previous 310,000-iteration worker.
const LEGACY_PBKDF2_ITERATIONS = 310000;
const encoder = new TextEncoder();

function json(data, status = 200, origin = "*") {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": origin,
      "access-control-allow-methods": "GET, POST, PUT, OPTIONS",
      "access-control-allow-headers": "Content-Type, Authorization",
      "vary": "Origin"
    }
  });
}
function b64(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s);
}
function unb64(s) {
  // Older releases stored salts as base64url; newer ones use standard base64.
  s = String(s || "").replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return Uint8Array.from(atob(s), c => c.charCodeAt(0));
}
async function sha256(value) {
  return b64(await crypto.subtle.digest("SHA-256", encoder.encode(value)));
}
async function derive(password, salt, iterations = PBKDF2_ITERATIONS) {
  const key = await crypto.subtle.importKey("raw", encoder.encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: unb64(salt), iterations, hash: "SHA-256" },
    key, 256
  );
  return b64(bits);
}
function equal(a, b) {
  const x = encoder.encode(a), y = encoder.encode(b);
  if (x.length !== y.length) return false;
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}
function randomId(bytes = 24) {
  const a = crypto.getRandomValues(new Uint8Array(bytes));
  return b64(a).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
function validUsername(value) {
  return /^[\p{L}\p{N}_.-]{3,24}$/u.test(value);
}
function bearer(request) {
  const h = request.headers.get("authorization") || "";
  return h.startsWith("Bearer ") ? h.slice(7).trim() : "";
}
async function readBody(request) {
  try { return await request.json(); } catch { return null; }
}
async function rateAllowed(env, request, username, action) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const key = await sha256(action + "|" + ip + "|" + String(username || "").toLowerCase());
  const now = Math.floor(Date.now() / 1000);
  await env.DB.prepare("DELETE FROM auth_attempts WHERE attempted_at < ?").bind(now - 3600).run();
  const row = await env.DB.prepare(
    "SELECT COUNT(*) AS n FROM auth_attempts WHERE attempt_key = ? AND attempted_at > ?"
  ).bind(key, now - 900).first();
  if ((row?.n || 0) >= 10) return false;
  await env.DB.prepare("INSERT INTO auth_attempts(attempt_key, attempted_at) VALUES(?, ?)")
    .bind(key, now).run();
  return true;
}
async function createSession(env, userId) {
  const token = randomId(32);
  const now = Math.floor(Date.now() / 1000);
  await env.DB.prepare("INSERT INTO sessions(token_hash,user_id,expires_at,created_at) VALUES(?,?,?,?)")
    .bind(await sha256(token), userId, now + SESSION_SECONDS, now).run();
  return token;
}
async function authenticate(env, request) {
  const token = bearer(request);
  if (!token || token.length < 32) return null;
  const row = await env.DB.prepare(
    "SELECT users.id, users.username, sessions.token_hash FROM sessions JOIN users ON users.id=sessions.user_id WHERE sessions.token_hash=? AND sessions.expires_at>?"
  ).bind(await sha256(token), Math.floor(Date.now() / 1000)).first();
  return row || null;
}
async function handle(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  if (request.method === "OPTIONS") return json({ ok: true });
  if (path === "/health" && request.method === "GET") {
    // تحقق فعلي من اتصال D1 والجداول، وليس من تشغيل Worker فقط.
    const tables = await env.DB.prepare(
      "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('users','sessions','user_data','auth_attempts') ORDER BY name"
    ).all();
    const names = (tables.results || []).map(row => row.name);
    const required = ["auth_attempts", "sessions", "user_data", "users"];
    const database = required.every(name => names.includes(name));
    return json({ ok: database, service: "azan-users-api", apiVersion: 2, database, tables: names }, database ? 200 : 503);
  }

  if (path === "/register" && request.method === "POST") {
    const body = await readBody(request);
    if (!body) return json({ ok: false, error: "invalid_json" }, 400);
    const username = String(body.username || "").trim().normalize("NFC");
    const password = String(body.password || "");
    const email = String(body.email || "").trim();
    if (!validUsername(username)) return json({ ok: false, error: "username_format", message: "اسم المستخدم يجب أن يكون 3 إلى 24 حرفًا إنجليزيًا أو رقمًا، ويمكن استخدام . _ -" }, 400);
    if (password.length < 8 || password.length > 128) return json({ ok: false, error: "password_length", message: "كلمة المرور يجب ألا تقل عن 8 أحرف" }, 400);
    if (email && (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))) return json({ ok: false, error: "email_format", message: "البريد الإلكتروني غير صحيح" }, 400);
    if (!(await rateAllowed(env, request, username, "register"))) return json({ ok: false, error: "rate_limited", message: "محاولات كثيرة، حاول بعد 15 دقيقة" }, 429);
    const id = randomId(18), salt = b64(crypto.getRandomValues(new Uint8Array(16))), hash = await derive(password, salt);
    try {
      await env.DB.prepare("INSERT INTO users(id,username,email,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?)")
        .bind(id, username, email || null, salt, hash, Math.floor(Date.now() / 1000)).run();
    } catch (e) {
      return json({ ok: false, error: "username_taken", message: "اسم المستخدم مستخدم بالفعل" }, 409);
    }
    const token = await createSession(env, id);
    return json({ ok: true, token, user: { id, username, email: email || null } }, 201);
  }

  if (path === "/login" && request.method === "POST") {
    const body = await readBody(request);
    if (!body) return json({ ok: false, error: "invalid_json" }, 400);
    const username = String(body.username || "").trim().normalize("NFC");
    const password = String(body.password || "");
    if (!username || !password) return json({ ok: false, error: "missing_credentials", message: "أدخل اسم المستخدم وكلمة المرور" }, 400);
    if (!(await rateAllowed(env, request, username, "login"))) return json({ ok: false, error: "rate_limited", message: "محاولات كثيرة، حاول بعد 15 دقيقة" }, 429);
    const user = await env.DB.prepare("SELECT id,username,email,password_salt,password_hash FROM users WHERE username=? COLLATE NOCASE")
      .bind(username).first();
    if (!user) return json({ ok: false, error: "invalid_credentials", message: "اسم المستخدم أو كلمة المرور غير صحيحة" }, 401);
    let actual = await derive(password, user.password_salt, PBKDF2_ITERATIONS);
    if (!equal(actual, user.password_hash)) {
      // Existing accounts were created with 310k PBKDF2 rounds and base64url salts.
      actual = await derive(password, user.password_salt, LEGACY_PBKDF2_ITERATIONS);
      if (!equal(actual, user.password_hash)) {
        return json({ ok: false, error: "invalid_credentials", message: "اسم المستخدم أو كلمة المرور غير صحيحة" }, 401);
      }
      // Upgrade the password hash after a successful legacy login.
      const salt = b64(crypto.getRandomValues(new Uint8Array(16)));
      const upgraded = await derive(password, salt, PBKDF2_ITERATIONS);
      await env.DB.prepare("UPDATE users SET password_salt=?, password_hash=? WHERE id=?")
        .bind(salt, upgraded, user.id).run();
    }
    const token = await createSession(env, user.id);
    return json({ ok: true, token, user: { id: user.id, username: user.username, email: user.email || null } });
  }

  if (path === "/logout" && request.method === "POST") {
    const token = bearer(request);
    if (token) await env.DB.prepare("DELETE FROM sessions WHERE token_hash=?").bind(await sha256(token)).run();
    return json({ ok: true });
  }

  const user = await authenticate(env, request);
  if (!user) return json({ ok: false, error: "unauthorized", message: "انتهت الجلسة، سجّل الدخول مجددًا" }, 401);

  if (path === "/me" && request.method === "GET") {
    return json({ ok: true, user: { id: user.id, username: user.username } });
  }
  if (path === "/sync" && request.method === "GET") {
    const row = await env.DB.prepare("SELECT data_json,updated_at FROM user_data WHERE user_id=?").bind(user.id).first();
    if (!row) return json({ ok: true, data: null, updated_at: null });
    try { return json({ ok: true, data: JSON.parse(row.data_json), updated_at: row.updated_at }); }
    catch { return json({ ok: false, error: "stored_data_invalid" }, 500); }
  }
  if (path === "/sync" && request.method === "PUT") {
    const body = await readBody(request);
    if (!body || !body.data || typeof body.data !== "object") return json({ ok: false, error: "invalid_data" }, 400);
    const settings = body.data.settings && typeof body.data.settings === "object" ? body.data.settings : {};
    const watched = body.data.watched && typeof body.data.watched === "object" ? body.data.watched : {};
    const data = JSON.stringify({ settings, watched });
    if (data.length > 500000) return json({ ok: false, error: "data_too_large" }, 413);
    const now = Math.floor(Date.now() / 1000);
    await env.DB.prepare(
      "INSERT INTO user_data(user_id,data_json,updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at"
    ).bind(user.id, data, now).run();
    return json({ ok: true, updated_at: now });
  }
  return json({ ok: false, error: "not_found" }, 404);
}
export default {
  async fetch(request, env) {
    try { return await handle(request, env); }
    catch (error) {
      console.error("[Azan users API] request failed:", error && error.stack ? error.stack : String(error));
      return json({ ok: false, error: "server_error", message: "حدث خطأ في الخادم" }, 500);
    }
  }
};
