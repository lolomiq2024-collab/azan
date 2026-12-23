package com.loai.azanhome;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.graphics.Color;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.SystemClock;
import android.util.Log;
import android.view.MotionEvent;
import android.view.ViewGroup;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import okhttp3.Call;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.ResponseBody;

/**
 * مستخرج روابط الفيديو (نسخة أندرويد من أداة extractor.py).
 *
 * يفتح الصفحة في WebView مخفي، ويلتقط من طلبات الشبكة أي رابط mp4 / mkv / m3u8 / m3u،
 * ثم يدخل كل مشغّل مضمَّن (iframe) مع Referer الصفحة ويحاول الضغط على زر التشغيل.
 * النتيجة قائمة روابط جاهزة للمشغّل (PlayerActivity): كل رابط بصيغة url|hdr:ref=..&ua=..
 */
final class LinkExtractor {

    interface Callback {
        /** entries فارغة إن لم يُعثر على شيء. status نص قصير لسبب الفشل. */
        void onDone(List<String> entries, String status);
    }

    private static final Pattern VIDEO = Pattern.compile(
            "https?://[^\\s\"'<>\\\\]+?\\.(?:mp4|mkv|m3u8|m3u)(?:[?#][^\\s\"'<>\\\\]*)?",
            Pattern.CASE_INSENSITIVE);

    private static final int MAX_EMBEDS = 10;
    private static final long TOTAL_TIMEOUT_MS = 75_000;
    private static final long PAGE_WAIT_MS = 7_000;
    // الإعلان القصير قد يصل قبل manifest الحلقة الكاملة؛ ننتظر بما يكفي
    // لالتقاط مشغل Arab HD قبل إنهاء الجمع.
    private static final long GRACE_AFTER_FOUND_MS = 15_000;

    /** يضغط على أزرار التشغيل الشائعة ويشغّل عناصر video، ويعيد روابط iframe الموجودة. */
    private static final String PLAY_JS =
            "(function(){try{"
            + "var v=document.querySelectorAll('video');"
            + "for(var i=0;i<v.length;i++){try{v[i].muted=true;var p=v[i].play();if(p&&p.catch)p.catch(function(){});}catch(e){}}"
            + "var sel=['.jw-icon-display','.vjs-big-play-button','.plyr__control--overlaid','.fp-play',"
            + "'.play-button','.play-btn','.play','[aria-label*=\"play\" i]','[title*=\"play\" i]','#player','video'];"
            + "for(var j=0;j<sel.length;j++){var e=document.querySelector(sel[j]);"
            + "if(e){try{e.click();}catch(x){}}}"
            + "var f=document.querySelectorAll('iframe[src]'),r=[];"
            + "for(var k=0;k<f.length;k++){var a=f[k].getAttribute('src');if(a){try{r.push(new URL(a,document.baseURI).href);}catch(x){}}}"
            + "var d=document.querySelectorAll('[data-embed],[data-embed-url]');"
            + "for(var q=0;q<d.length;q++){try{var z=d[q].getAttribute('data-embed');"
            + "if(!z)z=d[q].getAttribute('data-embed-url');"
            + "var p=new DOMParser().parseFromString(z,'text/html'),x=p.querySelectorAll('iframe[src]');"
            + "if(!x.length&&z&&/^https?:\\/\\//i.test(z)){if(r.indexOf(z)<0)r.push(z);}"
            + "for(var w=0;w<x.length;w++){var a=x[w].getAttribute('src');if(a){try{var h=new URL(a,document.baseURI).href;if(r.indexOf(h)<0)r.push(h);}catch(y){}}}}catch(y){}}"
            + "return JSON.stringify(r);}catch(e){return '[]';}})();";

    private static final String TAG = "AzanExtract";
    /** مسار الاستخراج السريع عبر Cloudflare Worker قبل تشغيل WebView الداخلي. */
    private static final String WORKER_EXTRACT_URL =
            "https://azan-http-extractor.salati-little.workers.dev/extract";
    private static final String WORKER_USER_AGENT =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
    private static final long WORKER_CONNECT_TIMEOUT_S = 6;
    private static final long WORKER_READ_TIMEOUT_S = 12;
    private static final long WORKER_CALL_TIMEOUT_S = 15;

    private final Activity activity;
    private final ViewGroup host;
    private final String pageUrl;
    private final Callback callback;
    private final int maxHeight;
    private final boolean bypassWorkerCache;
    private final Handler ui = new Handler(Looper.getMainLooper());

    private WebView web;
    private volatile Call workerCall;
    private String userAgent = "";
    private boolean finished = false;
    private boolean cancelled = false;
    private boolean continueAllEmbedsAfterWorker = false;

    /** url -> referer (بالترتيب) */
    private final Map<String, String> found = new LinkedHashMap<>();
    private final List<String> queue = new ArrayList<>();
    private final Map<String, String> queuedReferers = new HashMap<>();
    private final List<String> visited = new ArrayList<>();
    private String currentPage;
    private long foundAt = 0;
    private int embedsOpened = 0;

    private final Runnable timeout = () -> finish("انتهت المهلة دون العثور على رابط");

    LinkExtractor(Activity activity, ViewGroup host, String pageUrl, Callback callback) {
        this(activity, host, pageUrl, 0, false, callback);
    }

    /** maxHeight > 0: عند وجود عدة روابط بجودات مختلفة يُقدَّم الأعلى جودة دون هذا الارتفاع. */
    LinkExtractor(Activity activity, ViewGroup host, String pageUrl, int maxHeight, Callback callback) {
        this(activity, host, pageUrl, maxHeight, false, callback);
    }

    /** bypassWorkerCache = true لتجاوز كاش Worker عند إعادة الاستخراج بعد فشل رابط محفوظ. */
    LinkExtractor(Activity activity, ViewGroup host, String pageUrl, int maxHeight,
            boolean bypassWorkerCache, Callback callback) {
        this.activity = activity;
        this.host = host;
        this.pageUrl = pageUrl;
        this.maxHeight = maxHeight;
        this.bypassWorkerCache = bypassWorkerCache;
        this.callback = callback;
    }

    void start() {
        continueAllEmbedsAfterWorker = isMyCimaEpisodePage(pageUrl);
        if (pageUrl != null && (pageUrl.startsWith("http://") || pageUrl.startsWith("https://"))) {
            tryWorkerFirst();
        } else {
            startWebExtraction();
        }
    }

    private void tryWorkerFirst() {
        final String endpoint = WORKER_EXTRACT_URL
                + "?url=" + Uri.encode(pageUrl)
                + (bypassWorkerCache ? "&refresh=1" : "");
        new Thread(() -> {
            Map<String, String> workerFound = new LinkedHashMap<>();
            try {
                OkHttpClient client = NetUtil.client(false).newBuilder()
                        .connectTimeout(WORKER_CONNECT_TIMEOUT_S, TimeUnit.SECONDS)
                        .readTimeout(WORKER_READ_TIMEOUT_S, TimeUnit.SECONDS)
                        .callTimeout(WORKER_CALL_TIMEOUT_S, TimeUnit.SECONDS)
                        .build();
                Request req = new Request.Builder()
                        .url(endpoint)
                        .header("Accept", "application/json")
                        .header("User-Agent", WORKER_USER_AGENT)
                        .build();
                Call call = client.newCall(req);
                workerCall = call;
                if (cancelled || finished) return;
                try (Response resp = call.execute()) {
                    if (!resp.isSuccessful()) {
                        Log.w(TAG, "Worker HTTP " + resp.code() + " -> fallback WebView");
                    } else {
                        ResponseBody body = resp.body();
                        String raw = body == null ? "" : body.string();
                        parseWorkerResponse(raw, workerFound);
                    }
                }
            } catch (Throwable t) {
                if (!cancelled) {
                    Log.w(TAG, "Worker failed -> fallback WebView: " + t.getMessage());
                }
            } finally {
                workerCall = null;
            }
            ui.post(() -> {
                if (finished || cancelled) return;
                if (!workerFound.isEmpty()) {
                    Log.i(TAG, "Worker extracted " + workerFound.size() + " stream(s)");
                    userAgent = WORKER_USER_AGENT;
                    found.putAll(workerFound);
                    if (isMyCimaEpisodePage(pageUrl)) {
                        // Worker منشور/مخزّن قد يعيد أول سيرفر فقط؛ اجمع بدائل صفحة المشاهدة أيضًا.
                        continueAllEmbedsAfterWorker = true;
                        startWebExtraction();
                    } else {
                        finish(null);
                    }
                } else {
                    startWebExtraction();
                }
            });
        }, "worker-extract").start();
    }

    private static boolean isMyCimaEpisodePage(String url) {
        if (url == null) return false;
        String lower = url.toLowerCase(Locale.ROOT);
        return (lower.contains("mycima") || lower.contains("laroza"))
                && lower.contains("vid=")
                && (lower.contains("watch.php") || lower.contains("video.php"));
    }

    private void parseWorkerResponse(String raw, Map<String, String> out) throws Exception {
        if (raw == null || raw.isEmpty()) return;
        JSONObject json = new JSONObject(raw);
        if (!json.optBoolean("ok", false)) return;
        String defaultRef = json.optString("referer", pageUrl);
        JSONArray videos = json.optJSONArray("videos");
        if (videos != null) {
            for (int i = 0; i < videos.length(); i++) {
                JSONObject v = videos.optJSONObject(i);
                if (v == null) continue;
                addWorkerCandidate(v.optString("url", ""), v.optString("referer", defaultRef), out);
            }
        }
        if (out.isEmpty()) {
            String top = json.optString("direct_url", json.optString("url", ""));
            addWorkerCandidate(top, defaultRef, out);
        }
    }

    private void addWorkerCandidate(String url, String ref, Map<String, String> out) {
        if (url == null) return;
        String trimmed = url.trim();
        if (!trimmed.startsWith("http://") && !trimmed.startsWith("https://")) return;
        if (isLikelyAdUrl(trimmed) || out.containsKey(trimmed)) return;
        out.put(trimmed, (ref != null && !ref.isEmpty()) ? ref : pageUrl);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void startWebExtraction() {
        if (finished || cancelled) return;
        web = new WebView(activity);
        web.setBackgroundColor(Color.BLACK);
        web.setFocusable(false);
        web.setFocusableInTouchMode(false);
        web.setAlpha(0f);   // مخفي لكنه يعمل (حجمه حقيقي كي تعمل أزرار التشغيل)
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setSupportMultipleWindows(false);
        if (!continueAllEmbedsAfterWorker) userAgent = s.getUserAgentString();

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onCreateWindow(WebView v, boolean dialog, boolean gesture, Message msg) {
                return false;   // لا نافذة منبثقة (إعلانات)
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                try {
                    String u = r.getUrl().toString();
                    if (isVideoUrl(u)) {
                        Map<String, String> h = r.getRequestHeaders();
                        String ref = h == null ? null : h.get("Referer");
                        record(u, ref);
                    }
                } catch (Throwable ignored) {
                }
                return null;   // لا نحجب شيئاً
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                // نمنع تحويلات الإعلانات في الصفحة الرئيسية: لا ننتقل إلا بأوامرنا نحن
                return r.isForMainFrame();
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                schedulePlayAttempts();
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                finish("انهارت عملية عرض الصفحة");
                return true;
            }
        });

        // حجم حقيقي خلف كل شيء، شفاف
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(1280, 720);
        host.addView(web, 0, lp);

        ui.postDelayed(timeout, TOTAL_TIMEOUT_MS);
        String initialPage = pageUrl;
        if (isMyCimaEpisodePage(pageUrl)) {
            Uri original = Uri.parse(pageUrl);
            String path = original.getPath();
            if (path != null) {
                String lowPath = path.toLowerCase(Locale.ROOT);
                String tail = lowPath.endsWith("watch.php") ? "watch.php"
                        : lowPath.endsWith("video.php") ? "video.php" : null;
                if (tail != null) {
                    initialPage = original.buildUpon().path(path.substring(0, path.length() - tail.length())
                            + "play.php").build().toString();
                }
            }
        }
        visited.add(initialPage);
        load(initialPage, null);
    }

    void cancel() {
        cancelled = true;
        Call call = workerCall;
        if (call != null) {
            try {
                call.cancel();
            } catch (Throwable ignored) {
            }
        }
        finish("أُلغي");
    }

    // ---------- التقاط الروابط ----------

    private static boolean isVideoUrl(String u) {
        if (u == null) return false;
        String path = u;
        int q = path.indexOf('?');
        if (q > 0) path = path.substring(0, q);
        path = path.toLowerCase(Locale.ROOT);
        return path.endsWith(".m3u8") || path.endsWith(".mp4") || path.endsWith(".mkv") || path.endsWith(".m3u");
    }

    /** روابط إعلانات شائعة قد تظهر قبل رابط الحلقة في صفحة المشاهدة. */
    private static boolean isLikelyAdUrl(String u) {
        if (u == null) return false;
        String s = u.toLowerCase(Locale.ROOT);
        String host = Uri.parse(u).getHost();
        host = host == null ? "" : host.toLowerCase(Locale.ROOT);
        if (host.contains("dailymotion.com") || host.contains("dmcdn.net")) return true;
        String[] markers = {"vast", "advert", "adserver", "ads/", "ads.",
                "promo", "trailer", "teaser", "preview", "preroll"};
        for (String marker : markers) if (s.contains(marker)) return true;
        return false;
    }

    /** يُستدعى من خيط الشبكة. */
    private void record(final String url, final String referer) {
        ui.post(() -> {
            // لا تسجل الإعلان أصلاً؛ تسجيله قد يجعله المصدر الأول في المشغل.
            if (finished || found.containsKey(url) || isLikelyAdUrl(url)) return;
            found.put(url, referer != null && !referer.isEmpty() ? referer : currentPage);
            if (foundAt == 0) {
                foundAt = SystemClock.uptimeMillis();
                // مهلة قصيرة لالتقاط رابط master بعد أول رابط
                if (!continueAllEmbedsAfterWorker) {
                    ui.postDelayed(() -> finish(null), GRACE_AFTER_FOUND_MS);
                }
            }
        });
    }

    // ---------- التنقل والتشغيل ----------

    private void load(String url, String referer) {
        if (finished || web == null) return;
        currentPage = url;
        Map<String, String> headers = new HashMap<>();
        if (referer != null) headers.put("Referer", referer);
        web.loadUrl(url, headers);
        // إن لم تُلتقط روابط خلال المهلة ننتقل إلى المشغّل التالي
        ui.postDelayed(() -> nextEmbed(url), PAGE_WAIT_MS + 1500);
    }

    private void schedulePlayAttempts() {
        final String page = currentPage;
        for (int i = 1; i <= 3; i++) {
            final int round = i;
            ui.postDelayed(() -> {
                if (finished || web == null || !page.equals(currentPage)) return;
                web.evaluateJavascript(PLAY_JS, value -> collectIframes(value, page));
                tapCenter();
            }, 1200L * round + (round == 1 ? 600 : 0));
        }
    }

    /** نقرة حقيقية في منتصف الشاشة لتشغيل المشغّلات داخل iframe من نطاق آخر. */
    private void tapCenter() {
        if (web == null) return;
        long t = SystemClock.uptimeMillis();
        float x = 640f, y = 360f;
        try {
            MotionEvent down = MotionEvent.obtain(t, t, MotionEvent.ACTION_DOWN, x, y, 0);
            MotionEvent up = MotionEvent.obtain(t, t + 60, MotionEvent.ACTION_UP, x, y, 0);
            web.dispatchTouchEvent(down);
            web.dispatchTouchEvent(up);
            down.recycle();
            up.recycle();
        } catch (Throwable ignored) {
        }
    }

    private void collectIframes(String jsValue, String parentPage) {
        if (jsValue == null || finished) return;
        try {
            // evaluateJavascript يعيد نصاً JSON مُغلَّفاً بعلامات اقتباس
            String raw = new JSONArray("[" + jsValue + "]").getString(0);
            JSONArray arr = new JSONArray(raw);
            for (int i = 0; i < arr.length(); i++) {
                String src = arr.getString(i);
                if (src == null || !src.startsWith("http")) continue;
                if (visited.contains(src) || queue.contains(src)) continue;
                queue.add(src);
                queuedReferers.put(src, parentPage);
            }
        } catch (Exception ignored) {
        }
    }

    private void nextEmbed(String fromPage) {
        if (finished || !fromPage.equals(currentPage)) return;
        if (foundAt != 0 && !continueAllEmbedsAfterWorker) return;   // وُجد رابط، ننتظر النهاية
        // أول مرة نتجاوز الصفحة الأصلية نضمن جمع روابط iframe منها
        if (queue.isEmpty() || embedsOpened >= MAX_EMBEDS) {
            finish(found.isEmpty() ? "لم يتم العثور على رابط فيديو" : null);
            return;
        }
        String next = queue.remove(0);
        visited.add(next);
        embedsOpened++;
        String referer = queuedReferers.remove(next);
        load(next, referer == null ? fromPage : referer);
    }

    // ---------- الإنهاء ----------

    private void finish(String failStatus) {
        if (finished) return;
        finished = true;
        ui.removeCallbacksAndMessages(null);
        Call call = workerCall;
        workerCall = null;
        if (call != null) {
            try {
                call.cancel();
            } catch (Throwable ignored) {
            }
        }
        final List<String> out = buildEntries();
        if (web != null) {
            try {
                host.removeView(web);
                web.stopLoading();
                web.destroy();
            } catch (Throwable ignored) {
            }
            web = null;
        }
        if (cancelled) return;
        callback.onDone(out, out.isEmpty() ? (failStatus != null ? failStatus : "لا توجد روابط") : null);
    }

    /** master أولاً ثم بقية m3u8 ثم mp4، كلٌّ مع الترويسات. */
    private List<String> buildEntries() {
        List<String> urls = new ArrayList<>(found.keySet());
        // Arab HD/trkarb هما مشغلا الحلقة في هذا المصدر؛ قد تظهر إعلانات
        // من نطاقات أخرى قبل الحلقة، لذلك نرتب حسب موثوقية المصدر أولاً.
        java.util.Collections.sort(urls, (a, b) -> {
            int score = candidateScore(b) - candidateScore(a);
            return score != 0 ? score : adScore(a) - adScore(b);
        });
        List<String> sorted = new ArrayList<>();
        for (String u : urls) if (isMaster(u)) sorted.add(u);
        for (String u : urls) if (!sorted.contains(u) && u.toLowerCase(Locale.ROOT).contains(".m3u8")) sorted.add(u);
        for (String u : urls) if (!sorted.contains(u)) sorted.add(u);
        if (maxHeight > 0) sorted = byQuality(sorted);
        List<String> out = new ArrayList<>();
        for (String u : sorted) {
            String ref = found.get(u);
            out.add(u + "|hdr:ref=" + Uri.encode(ref == null ? pageUrl : ref)
                    + "&ua=" + Uri.encode(userAgent));
        }
        return out;
    }

    private static final Pattern QUALITY = Pattern.compile("(?<![0-9])(2160|1440|1080|720|576|480|360|240)(?![0-9])");

    /** الارتفاع المذكور في مسار الرابط (مثل 480 أو 720p)، أو 0 إن لم يُذكر. */
    private static int heightOf(String u) {
        String path = u;
        int q = path.indexOf('?');
        if (q > 0) path = path.substring(0, q);
        Matcher m = QUALITY.matcher(path.toLowerCase(Locale.ROOT));
        int h = 0;
        while (m.find()) h = Integer.parseInt(m.group(1));
        return h;
    }

    /**
     * ترتيب لسقف الجودة: master أولاً (المشغّل يختار منه دون السقف)، ثم الروابط المعلنة جودتها دون السقف
     * من الأعلى للأدنى (480 قبل 360)، ثم غير المعلنة، وأخيراً الأعلى من السقف كاحتياط.
     */
    private List<String> byQuality(List<String> in) {
        List<String> master = new ArrayList<>();
        List<String> within = new ArrayList<>();
        List<String> unknown = new ArrayList<>();
        List<String> above = new ArrayList<>();
        for (String u : in) {
            int h = heightOf(u);
            if (isMaster(u)) master.add(u);
            else if (h == 0) unknown.add(u);
            else if (h <= maxHeight) within.add(u);
            else above.add(u);
        }
        java.util.Collections.sort(within, (a, b) -> heightOf(b) - heightOf(a));   // ثابت: يحفظ ترتيب المتساوي
        List<String> out = new ArrayList<>(master);
        out.addAll(within);
        out.addAll(unknown);
        out.addAll(above);
        return out;
    }

    private static boolean isMaster(String u) {
        Matcher m = Pattern.compile("master|playlist", Pattern.CASE_INSENSITIVE).matcher(u);
        return m.find() && u.toLowerCase(Locale.ROOT).contains(".m3u8");
    }

    private static int adScore(String u) {
        String s = u == null ? "" : u.toLowerCase(Locale.ROOT);
        int score = 0;
        String[] markers = {"vast", "advert", "adserver", "ads/", "ads.", "promo", "trailer", "teaser", "preview"};
        for (String marker : markers) if (s.contains(marker)) score += 10;
        return score;
    }

    private static int candidateScore(String u) {
        if (isLikelyAdUrl(u)) return -1000;
        String host = Uri.parse(u).getHost();
        host = host == null ? "" : host.toLowerCase(Locale.ROOT);
        if (host.equals("arabhd.onl") || host.endsWith(".arabhd.onl")) return 300;
        if (host.contains("trkarb") || host.endsWith("artrk.online")) return 250;
        return 0;
    }
}
