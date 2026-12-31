/* Azan Cloud Accounts — isolated from the media extractor */
(function () {
  'use strict';
  if (window.__azanAccountsLoaded) return;
  window.__azanAccountsLoaded = true;

  const API = 'https://azan-users-api.salati-little.workers.dev';
  const AUTH_KEY = 'azan_cloud_auth_v1';
  const GUEST_KEY = 'azan_guest_backup_v1';
  const WATCH_KEY = 'azan_vod_watched_v1';
  let auth = null, busy = false, suppressSync = false, pushTimer = null, lastRemoteAt = 0;
  let mode = 'login';

  const $ = id => document.getElementById(id);
  const readJson = (key, fallback) => {
    try { return JSON.parse(localStorage.getItem(key) || 'null') || fallback; }
    catch (_) { return fallback; }
  };
  const localData = () => ({
    settings: readJson('azanS', window.S || {}),
    watched: readJson(WATCH_KEY, {})
  });
  const saveAuth = () => {
    try {
      if (auth) localStorage.setItem(AUTH_KEY, JSON.stringify(auth));
      else localStorage.removeItem(AUTH_KEY);
    } catch (_) {}
    paintButton();
  };
  const api = async (path, options = {}) => {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
    if (auth && auth.token) headers.Authorization = 'Bearer ' + auth.token;
    let response;
    try {
      response = await fetch(API + path, Object.assign({ method: 'GET', mode: 'cors', cache: 'no-store' }, options, { headers }));
    } catch (_) {
      throw new Error('تعذّر الاتصال بخدمة الحسابات. تحقق من الإنترنت وحاول مجددًا.');
    }
    let body = {};
    try { body = await response.json(); } catch (_) {}
    if (!response.ok || body.ok === false) throw new Error(body.message || 'تعذّر تنفيذ الطلب (' + response.status + ')');
    return body;
  };
  const guestBackup = () => {
    if (localStorage.getItem(GUEST_KEY)) return;
    try { localStorage.setItem(GUEST_KEY, JSON.stringify(localData())); } catch (_) {}
  };
  const applyData = data => {
    if (!data || typeof data !== 'object') return;
    suppressSync = true;
    try {
      const settings = data.settings && typeof data.settings === 'object' ? data.settings : {};
      if (window.S && typeof window.S === 'object') {
        Object.keys(window.S).forEach(k => { delete window.S[k]; });
        Object.keys(settings).forEach(k => { window.S[k] = settings[k]; });
      }
      localStorage.setItem('azanS', JSON.stringify(settings));
      localStorage.setItem(WATCH_KEY, JSON.stringify(data.watched && typeof data.watched === 'object' ? data.watched : {}));
      if (typeof window.save === 'function') window.save();
    } catch (_) {}
    suppressSync = false;
    try { if (typeof window.paintHome === 'function') window.paintHome(); } catch (_) {}
    try { if (typeof window.tick === 'function') window.tick(); } catch (_) {}
    try { if (window.scr === 'settings' && typeof window.renderSettings === 'function') window.renderSettings(); } catch (_) {}
    try { if (window.scr === 'vod' && typeof window.vodRender === 'function') window.vodRender(); } catch (_) {}
  };
  const pushNow = async () => {
    if (!auth || suppressSync || busy) return;
    const body = await api('/sync', { method: 'PUT', body: JSON.stringify({ data: localData() }) });
    lastRemoteAt = Number(body.updated_at || Math.floor(Date.now() / 1000));
  };
  const schedulePush = () => {
    if (!auth || suppressSync) return;
    if (pushTimer) clearTimeout(pushTimer);
    pushTimer = setTimeout(() => {
      pushTimer = null;
      pushNow().catch(err => console.warn('[Azan accounts] sync failed:', err.message));
    }, 1200);
  };
  const pullNow = async (allowReplace) => {
    const body = await api('/sync');
    const stamp = Number(body.updated_at || 0);
    if (!body.data) {
      await pushNow();
      return;
    }
    if (allowReplace && stamp > lastRemoteAt) {
      applyData(body.data);
      lastRemoteAt = stamp;
    }
  };
  const restoreGuest = () => {
    const backup = readJson(GUEST_KEY, null);
    if (backup) applyData(backup);
    try { localStorage.removeItem(GUEST_KEY); } catch (_) {}
  };

  function make(tag, attrs, parent) {
    const el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(k => {
      if (k === 'text') el.textContent = attrs[k];
      else if (k === 'html') el.innerHTML = attrs[k];
      else if (k === 'style') el.style.cssText = attrs[k];
      else el.setAttribute(k, attrs[k]);
    });
    (parent || document.body).appendChild(el);
    return el;
  }
  const style = make('style', { text:
    '#azanAccountBtn{position:absolute;top:34px;right:44px;z-index:90;padding:14px 28px;border:2px solid rgba(255,255,255,.55);border-radius:28px;background:rgba(8,22,40,.78);color:#fff;font:700 24px Tajawal,Arial;cursor:pointer}' +
    '#azanAccountBtn:focus{outline:3px solid #f3d98b}' +
    '#azanAccountShade{display:none;position:absolute;inset:0;z-index:100;background:rgba(0,0,0,.82);direction:rtl;align-items:center;justify-content:center;font-family:Tajawal,Arial;color:#fff}' +
    '#azanAccountShade.on{display:flex}' +
    '#azanAccountPanel{width:680px;max-width:90%;padding:38px 44px;border-radius:26px;background:linear-gradient(145deg,#14294b,#081323);border:2px solid rgba(243,217,139,.65);box-shadow:0 20px 70px #000;text-align:center}' +
    '#azanAccountPanel h2{font-size:38px;color:#f3d98b;margin:0 0 8px}' +
    '#azanAccountPanel .sub{font-size:19px;opacity:.8;margin-bottom:22px}' +
    '#azanAccountPanel input{display:block;width:100%;margin:12px 0;padding:15px 18px;border-radius:12px;border:2px solid #65748d;background:#fff;color:#111;font:24px Tajawal,Arial;direction:ltr;text-align:left;user-select:text;-webkit-user-select:text}' +
    '#azanAccountPanel button{margin:10px 5px 0;padding:12px 26px;border:0;border-radius:12px;background:#d9bd69;color:#152238;font:700 22px Tajawal,Arial;cursor:pointer}' +
    '#azanAccountPanel button.alt{background:#344966;color:#fff}' +
    '#azanAccountMsg{min-height:30px;margin-top:15px;font-size:19px;line-height:1.5;color:#ffe7a0}' +
    '#azanAccountClose{float:left;background:transparent!important;color:#fff!important;font-size:28px!important;padding:0 8px!important;margin:0!important}' +
    '#azanAccountUser{font-size:21px;opacity:.9;margin:12px 0}'
  });
  const btn = make('button', { id: 'azanAccountBtn', type: 'button', text: 'حسابي' }, $('stage') || document.body);
  const shade = make('div', { id: 'azanAccountShade' }, $('stage') || document.body);
  const panel = make('div', { id: 'azanAccountPanel' }, shade);
  const close = make('button', { id: 'azanAccountClose', type: 'button', text: '×' }, panel);
  const heading = make('h2', { text: 'حساب أذان' }, panel);
  const sub = make('div', { class: 'sub', text: 'احفظ إعداداتك وسجل مشاهدتك وانتقل بها إلى أي هاتف' }, panel);
  const userLine = make('div', { id: 'azanAccountUser' }, panel);
  const username = make('input', { id: 'azanAccountUsername', type: 'text', placeholder: 'اسم المستخدم', autocomplete: 'username', maxlength: '24' }, panel);
  const password = make('input', { id: 'azanAccountPassword', type: 'password', placeholder: 'كلمة المرور (8 أحرف على الأقل)', autocomplete: 'current-password', maxlength: '128' }, panel);
  const email = make('input', { id: 'azanAccountEmail', type: 'email', placeholder: 'البريد الإلكتروني (اختياري)', autocomplete: 'email', maxlength: '254' }, panel);
  const msg = make('div', { id: 'azanAccountMsg', role: 'status' }, panel);
  const submit = make('button', { type: 'button', text: 'تسجيل الدخول' }, panel);
  const toggle = make('button', { type: 'button', class: 'alt', text: 'إنشاء حساب جديد' }, panel);
  const logout = make('button', { type: 'button', class: 'alt', text: 'تسجيل الخروج' }, panel);
  const closeBtn = make('button', { type: 'button', class: 'alt', text: 'إغلاق' }, panel);

  function paintButton() {
    btn.textContent = auth && auth.user ? ('حساب: ' + auth.user.username) : 'حسابي';
  }
  function showMessage(text) { msg.textContent = text || ''; }
  function setMode(next) {
    mode = next;
    const registering = mode === 'register';
    heading.textContent = registering ? 'إنشاء حساب أذان' : 'تسجيل الدخول';
    sub.textContent = registering ? 'اسم المستخدم وكلمة المرور مطلوبان، والبريد الإلكتروني اختياري' : 'سجّل الدخول لاستعادة إعداداتك وسجل مشاهدتك';
    email.style.display = registering ? 'block' : 'none';
    submit.textContent = registering ? 'إنشاء الحساب' : 'تسجيل الدخول';
    toggle.textContent = registering ? 'لدي حساب بالفعل' : 'إنشاء حساب جديد';
    username.value = '';
    password.value = '';
    email.value = '';
    showMessage('');
  }
  function showPanel() {
    shade.className = 'on';
    if (auth && auth.user) {
      heading.textContent = 'حساب أذان';
      sub.textContent = 'بياناتك محفوظة سحابيًا ومتزامنة مع أجهزتك';
      userLine.textContent = 'مسجّل الدخول باسم: ' + auth.user.username;
      username.style.display = password.style.display = email.style.display = submit.style.display = toggle.style.display = 'none';
      logout.style.display = 'inline-block';
      showMessage('يمكنك تسجيل الخروج دون حذف بيانات الحساب.');
    } else {
      userLine.textContent = '';
      username.style.display = password.style.display = submit.style.display = toggle.style.display = 'block';
      logout.style.display = 'none';
      setMode(mode);
    }
  }
  function hidePanel() { shade.className = ''; }
  btn.addEventListener('click', showPanel);
  close.addEventListener('click', hidePanel);
  closeBtn.addEventListener('click', hidePanel);
  shade.addEventListener('click', e => { if (e.target === shade) hidePanel(); });
  toggle.addEventListener('click', () => setMode(mode === 'login' ? 'register' : 'login'));
  submit.addEventListener('click', async () => {
    if (busy) return;
    const u = username.value.trim(), p = password.value, em = email.value.trim();
    if (!u || !p) { showMessage('أدخل اسم المستخدم وكلمة المرور.'); return; }
    if (mode === 'register' && p.length < 8) { showMessage('كلمة المرور يجب ألا تقل عن 8 أحرف.'); return; }
    busy = true; submit.disabled = true; showMessage('جارٍ الاتصال…');
    try {
      if (mode === 'register') guestBackup();
      const result = await api(mode === 'register' ? '/register' : '/login', {
        method: 'POST', headers: {}, body: JSON.stringify({ username: u, password: p, ...(mode === 'register' && em ? { email: em } : {}) })
      });
      auth = { token: result.token, user: result.user };
      saveAuth();
      const remote = await api('/sync');
      if (remote.data) {
        lastRemoteAt = Number(remote.updated_at || 0);
        applyData(remote.data);
      } else {
        await pushNow();
      }
      password.value = '';
      showPanel();
      showMessage('تم تسجيل الدخول ومزامنة بيانات الحساب بنجاح.');
    } catch (e) {
      showMessage(e.message || 'حدث خطأ، حاول مجددًا.');
    } finally {
      busy = false; submit.disabled = false;
    }
  });
  logout.addEventListener('click', async () => {
    if (busy) return;
    busy = true; logout.disabled = true;
    try { await api('/logout', { method: 'POST', body: '{}' }); } catch (_) {}
    auth = null; saveAuth(); lastRemoteAt = 0; restoreGuest();
    busy = false; logout.disabled = false; hidePanel();
  });

  /* أي تغيير في الإعدادات الحالية يحفظ محليًا كالمعتاد، ثم يرسل نسخة آمنة للحساب */
  if (typeof window.save === 'function') {
    const originalSave = window.save;
    window.save = function () {
      originalSave.apply(this, arguments);
      schedulePush();
    };
  }
  if (typeof window.vodMarkWatched === 'function') {
    const originalWatched = window.vodMarkWatched;
    window.vodMarkWatched = function (key) {
      originalWatched.apply(this, arguments);
      schedulePush();
    };
  }

  async function boot() {
    auth = readJson(AUTH_KEY, null);
    paintButton();
    if (!auth || !auth.token) return;
    try {
      const me = await api('/me');
      auth.user = me.user || auth.user;
      saveAuth();
      await pullNow(true);
    } catch (e) {
      auth = null; saveAuth();
      console.warn('[Azan accounts] session restore failed:', e.message);
    }
  }
  boot();
  setInterval(() => {
    if (!auth || busy || pushTimer) return;
    pullNow(true).catch(e => console.warn('[Azan accounts] refresh failed:', e.message));
  }, 45000);
  window.addEventListener('focus', () => {
    if (auth && !busy && !pushTimer) pullNow(true).catch(() => {});
  });
})();