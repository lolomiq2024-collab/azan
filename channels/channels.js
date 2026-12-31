/* ===== قنوات try-IPTV: تُقرأ channels/iptv.m3u وتُصنّف بحسب اسم القناة قبل دمجها في Live ===== */
(function () {
  "use strict";
  var SRC = "https://raw.githubusercontent.com/lolomiq2024-collab/try-IPTV/main/channels/iptv.m3u";
  var KEY = "tryiptv_m3u";
  if (typeof window.ownParse !== "function" || typeof window.ipGet !== "function") return;

  var baseParse = window.ownParse;
  var extra = [];

  /* قنوات هذا الملف تسبق القائمة الخاصة، وتبقى بعد كل تحديث لها */
  window.ownParse = function (txt) {
    var own = baseParse(txt), names = {}, i;
    for (i = 0; i < extra.length; i++) names[extra[i].t] = 1;
    return extra.concat(own.filter(function (c) { return !names[c.t]; }));
  };

  function use(txt) {
    var list = [];
    try { list = baseParse(txt); } catch (e) {}
    if (!list.length) return false;
    var old = {};
    extra.forEach(function (c) { old[c.t] = 1; });
    extra = list;
    window.IP_OWN = list.concat(window.IP_OWN.filter(function (c) {
      return !old[c.t] && !list.some(function (n) { return n.t === c.t; });
    }));
    window.ipMerge(window.IP_LAST.concat(window.IP_SEED));
    window.ipRefresh();
    return true;
  }

  function load() {
    window.ipGet(SRC, function (t) {
      if (t && use(t)) { try { localStorage.setItem(KEY, t); } catch (e) {} }
    }, 10000);
  }

  try { var saved = localStorage.getItem(KEY); if (saved) use(saved); } catch (e) {}
  load();
  /* روابط البث قد تتغيّر: إعادة القراءة كل 10 دقائق */
  setInterval(load, 10 * 60 * 1000);
})();
