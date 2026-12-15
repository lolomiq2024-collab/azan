package com.loai.azanhome;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.text.InputType;
import android.widget.EditText;
import org.json.JSONArray;
import org.json.JSONObject;
import android.app.role.RoleManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Color;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.MultiFormatWriter;
import com.google.zxing.common.BitMatrix;

import java.io.File;
import java.io.ByteArrayOutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.util.Iterator;
import java.util.List;

/**
 * Azan Home — يعرض الصفحة المدمجة (assets/index.html) بملء الشاشة.
 * البث المباشر يُشغَّل في PlayerActivity (ExoPlayer / Media3).
 * زر الرجوع وزر Home لا يُخرجان من التطبيق (وضع كشك)،
 * والخروج للانشر الأصلي للشاشة يتم فقط من إعدادات التطبيق (العودة إلى الشاشة).
 * By Loai.miqdadi
 */
public class MainActivity extends Activity {

    private static final String START_URL = "file:///android_asset/index.html";
    private WebView web;
    private FrameLayout root;
    private MoviesPanel movies;      // أفلام ومسلسلات (يوتيوب)، فوق الصفحة
    private boolean adhanActive = false;
    private static final int REQ_PLAYER = 10;
    private static final int REQ_HOME_ROLE = 11;
    private boolean playerOpen = false;
    private long roleAskedAt = 0;
    /** ما يعرضه المشغّل المدمج الآن (بث مباشر أو فيلم أو حلقة). */
    private Playback playingNow;
    /** ما أغلقه الأذان أو أجّله، ويُفتح بعد انتهائه. */
    private Playback pending;

    // بيانات آخر تشغيل لاستخراج مباشر احتياطي إذا فشل رابط direct_url المحفوظ
    private String lastFallbackUrl = null;
    private String lastFallbackTitle = null;
    private int lastFallbackMaxHeight = 0;
    private boolean usedCachedDirectUrl = false;
    /** ريموت الهاتف المحلي: يعمل حتى لو كان التطبيق هو اللانشر الرئيسي. */
    private RemoteServer remoteServer;

    /** جسر بين الصفحة والتطبيق: يُعرَّف في الصفحة باسم window.HomeBridge. */
    public class HomeBridge {
        /** يفتح لانشر الشاشة الأصلي (أول لانشر في الجهاز غير هذا التطبيق). */
        @JavascriptInterface
        public void exitToLauncher() {
            runOnUiThread(new Runnable() {
                @Override public void run() { openOtherHome(); }
            });
        }

        /** يجلب نص رابط (قوائم M3U) مباشرة من الشبكة خارج الـ WebView، ويعيده للصفحة عبر window.__nf(id, text).
         *  لا تُقبل شهادة HTTPS غير صالحة: القائمة المعدّلة قد تحقن محتوى داخل الصفحة. */
        @JavascriptInterface
        public void fetchText(final String url, final int id) {
            new Thread(new Runnable() {
                @Override public void run() {
                    String out = null;
                    try {
                        out = httpGet(url);
                    } catch (Throwable ignored) {
                    }
                    final String res = out;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (web == null) return;
                            String js = "window.__nf(" + id + ","
                                    + (res == null ? "null" : org.json.JSONObject.quote(res)) + ");";
                            web.evaluateJavascript(js, null);
                        }
                    });
                }
            }).start();
        }

        String httpGet(String url) throws Exception {
            java.net.HttpURLConnection c = null;
            try {
                c = (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
                Tls.apply(MainActivity.this, c);
                c.setConnectTimeout(8000);
                c.setReadTimeout(15000);
                c.setInstanceFollowRedirects(true);
                c.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 10) AzanHome");
                if (c.getResponseCode() != 200) return null;
                java.io.InputStream in = c.getInputStream();
                java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[16384];
                int n;
                int total = 0;
                while ((n = in.read(buf)) > 0 && total < 30000000) {
                    bo.write(buf, 0, n);
                    total += n;
                }
                in.close();
                return bo.toString("UTF-8");
            } finally {
                if (c != null) c.disconnect();
            }
        }

        /** يفتح «أفلام ومسلسلات» بملء الشاشة. */
        @JavascriptInterface
        public void openMovies() {
            runOnUiThread(() -> showMovies());
        }

        /** «تشغيل من رابط» و VOD: يعيد القائمة ومعلومات TMDB للصفحة ويحدّث كاش links.json تلقائياً. */
        @JavascriptInterface
        public void loadVod(final int id) {
            new Thread(() -> {
                final String list = loadRemote("extract_list.json", "list", false);
                final String meta = loadRemote("vod_meta.json", "meta", true);
                loadRemote("links.json", "links", true);
                runOnUiThread(() -> js("if(window.__vod){window.__vod(" + id + ","
                        + jsString(list) + "," + jsString(meta) + ");}"));
            }).start();
        }

        /** بلاطة series: نسخة من VOD بقائمتها ومعلوماتها الخاصة، وتحدّث كاش links.json تلقائياً. */
        @JavascriptInterface
        public void loadSeries(final int id) {
            new Thread(() -> {
                final String list = loadRemote("series_list.json", "slist", false);
                final String meta = loadRemote("series_meta.json", "smeta", true);
                loadRemote("links.json", "links", true);
                runOnUiThread(() -> js("if(window.__vod){window.__vod(" + id + ","
                        + jsString(list) + "," + jsString(meta) + ");}"));
            }).start();
        }

        /** يجلب ملف links.json الموحد ويعيده عبر window.__links(id, linksJson). */
        @JavascriptInterface
        public void loadLinks(final int id) {
            new Thread(() -> {
                final String links = loadRemote("links.json", "links", true);
                runOnUiThread(() -> js("if(window.__links){window.__links(" + id + ","
                        + jsString(links) + ");}"));
            }).start();
        }

        /** احتياطي البوستر: يعيده كصورة مضمّنة عبر window.__poster(url, data) حين يفشل WebView في تحميله. */
        @JavascriptInterface
        public void posterFallback(final String url) {
            if (url == null || !url.startsWith("https://" + POSTER_HOST + "/")) return;
            new Thread(() -> {
                Poster p = MainActivity.this.loadPoster(url);
                if (p == null) return;
                final String data = "data:" + p.type + ";base64,"
                        + android.util.Base64.encodeToString(p.data, android.util.Base64.NO_WRAP);
                runOnUiThread(() -> js("if(window.__poster){window.__poster(" + jsString(url) + ","
                        + jsString(data) + ");}"));
            }).start();
        }

        /** يستخرج رابط الفيديو من الصفحة ويشغّله (ويستخدم direct_url من links.json إن وُجد). */
        @JavascriptInterface
        public void playExtract(final String url, final String title) {
            runOnUiThread(() -> {
                if (extractor != null || playerOpen || adhanActive) return;
                if (url != null && url.startsWith("http")) playWithDirectFallback(url, title, 0);
            });
        }

        /** بلاطة series: مثل playExtract لكن بجودة لا تتجاوز SERIES_MAX_HEIGHT (للشاشات القديمة). */
        @JavascriptInterface
        public void playSeries(final String url, final String title) {
            runOnUiThread(() -> {
                if (extractor != null || playerOpen || adhanActive) return;
                if (url != null && url.startsWith("http")) {
                    playWithDirectFallback(url, title, SERIES_MAX_HEIGHT);
                }
            });
        }

        /** نافذة إدخال رابط يدوي. */
        @JavascriptInterface
        public void askExtractUrl() {
            runOnUiThread(() -> MainActivity.this.askExtractUrl());
        }

        /** بداية الأذان: يتوقف الفيديو وتظهر شاشة الأذان. */
        @JavascriptInterface
        public void adhanStarted() {
            runOnUiThread(() -> {
                adhanActive = true;
                adhanConfirmed = true;
                adhanHandledAt = System.currentTimeMillis();
                if (movies != null) {
                    movies.hold();
                    pageFocus(true);
                }
            });
        }

        /** انتهاء الأذان: يكمل الفيديو من حيث توقف. */
        @JavascriptInterface
        public void adhanEnded() {
            runOnUiThread(() -> {
                adhanActive = false;
                if (movies != null) {
                    pageFocus(false);
                    movies.release();
                }
                // قد يحتاج PlayerActivity دورة واجهة إضافية بعد finishActivity؛
                // أعد المحاولة فوراً ثم بعد مهلة قصيرة كي لا يضيع الاستئناف.
                resumePending();
                adhanHandler.postDelayed(() -> resumePending(), 350);
            });
        }

        /** يُظهر لوحة المفاتيح (لتغيير اسم قناة بالريموت). */
        @JavascriptInterface
        public void showKeyboard() {
            runOnUiThread(() -> {
                InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
                if (imm != null && web != null) {
                    web.requestFocus();
                    imm.showSoftInput(web, 0);
                }
            });
        }

        @JavascriptInterface
        public void hideKeyboard() {
            runOnUiThread(() -> {
                InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
                if (imm != null && web != null) {
                    imm.hideSoftInputFromWindow(web.getWindowToken(), 0);
                    immersive();
                }
            });
        }

        /** يشغّل قناة بث مباشر في المشغّل المستقل. urlsJson: مصفوفة روابط. */
        @JavascriptInterface
        public void playLive(final String title, final String urlsJson) {
            runOnUiThread(() -> {
                if (web == null) {
                    openPlayer(title, urlsJson);
                    return;
                }
                web.evaluateJavascript(
                        "(function(){try{return JSON.stringify(window.__lastChannelHeaders||{});}catch(e){return '{}';}})()",
                        val -> {
                            String hdrJson = "{}";
                            try {
                                Object parsed = new org.json.JSONTokener(val).nextValue();
                                if (parsed instanceof String) hdrJson = (String) parsed;
                            } catch (Throwable ignored) {
                            }
                            openPlayerWithHeaders(title, urlsJson, hdrJson);
                        });
            });
        }

        /** يغلق المشغّل (مثلاً عند الأذان). */
        @JavascriptInterface
        public void stopVideo() {
            runOnUiThread(() -> {
                if (!playerOpen) return;
                if (playingNow != null) {
                    pending = playingNow;
                    pending.resume = true;
                    pending.fresh = false;   // قد تنتهي صلاحية الرابط أثناء الأذان
                }
                finishActivity(REQ_PLAYER);
            });
        }

        @JavascriptInterface
        public boolean isDefaultLauncher() {
            return isDefaultHome();
        }

        @JavascriptInterface
        public void setAsLauncher() {
            runOnUiThread(() -> requestDefaultHome());
        }

        @JavascriptInterface
        public boolean canStartOnBoot() {
            return Build.VERSION.SDK_INT < 29 || Settings.canDrawOverlays(MainActivity.this);
        }

        @JavascriptInterface
        public void allowStartOnBoot() {
            runOnUiThread(() -> requestOverlayPermission());
        }
    }

    // ---------- مؤقّت الأذان الأصلي ----------
    // الصفحة (tick) تُطلق الأذان عادةً، لكنها تتجمّد وهي خلف المشغّل فيفوت الأذان.
    // إن لم تُطلقه الصفحة خلال 3 ثوانٍ من موعده يتولاه التطبيق نفسه.

    private static final String[] ADHAN_KEYS = {"fajr", "dhuhr", "asr", "maghrib", "isha", "fajr"};
    private static final long ADHAN_GRACE_MS = 3000;
    private static final long ADHAN_WINDOW_MS = 60000;
    private final android.os.Handler adhanHandler =
            new android.os.Handler(android.os.Looper.getMainLooper());
    private final long[] adhanTimes = new long[6];
    private boolean adhanHaveTimes = false;
    private int adhanReadTick = 0;
    /** آخر مرة أبلغت فيها الصفحة أنها أطلقت الأذان. */
    private long adhanHandledAt = 0;
    /** موعد آخر أذان فُحص (كي لا يُعالَج مرتين). */
    private long adhanFiredAt = 0;
    /** false بعد أن يطلق التطبيق الأذان، إلى أن تؤكد الصفحة ذلك. */
    private boolean adhanConfirmed = true;

    private final Runnable adhanWatch = new Runnable() {
        @Override public void run() {
            adhanHandler.postDelayed(this, 2000);
            try { adhanCheck(); } catch (Throwable ignored) { }
        }
    };

    /** مؤقّت أمان: إن لم تستجب الصفحة خلال 20 ثانية يُحرَّر القفل ويُستأنف المشغّل. */
    private final Runnable adhanGuard = new Runnable() {
        @Override public void run() {
            if (adhanActive && !adhanConfirmed) {
                adhanActive = false;
                resumePending();
            }
        }
    };

    private void adhanCheck() {
        if (web == null) return;
        if (!adhanHaveTimes || ++adhanReadTick % 15 == 0) readAdhanTimes();
        long now = System.currentTimeMillis();
        for (int i = 0; i < adhanTimes.length; i++) {
            long t = adhanTimes[i];
            if (t <= 0 || adhanFiredAt == t) continue;
            long late = now - t;
            if (late < ADHAN_GRACE_MS || late >= ADHAN_WINDOW_MS) continue;
            adhanFiredAt = t;
            // الصفحة أطلقته بنفسها: لا شيء نفعله
            if (adhanHandledAt >= t || adhanActive) continue;
            fireAdhan(ADHAN_KEYS[i]);
            return;
        }
    }

    /** يقرأ أوقات الصلاة (مللي ثانية) من متغيرات الصفحة: اليوم الخمس + فجر الغد. */
    private void readAdhanTimes() {
        try {
            web.evaluateJavascript(
                    "(function(){try{return JSON.stringify([tms.fajr,tms.dhuhr,tms.asr,"
                            + "tms.maghrib,tms.isha,tmsN.fajr]);}catch(e){return '';}})()",
                    value -> {
                        try {
                            Object o = new org.json.JSONTokener(value).nextValue();
                            if (!(o instanceof String) || ((String) o).isEmpty()) return;
                            JSONArray a = new JSONArray((String) o);
                            if (a.length() < 6) return;
                            for (int i = 0; i < 6; i++) adhanTimes[i] = a.optLong(i, 0);
                            adhanHaveTimes = true;
                        } catch (Throwable ignored) {
                        }
                    });
        } catch (Throwable ignored) {
        }
    }

    /** الصفحة لم تُطلق الأذان (متجمّدة خلف المشغّل): يوقف التطبيق الفيديو ويُطلقه عنها. */
    private void fireAdhan(String key) {
        adhanActive = true;
        adhanConfirmed = false;
        if (playerOpen) {
            if (playingNow != null) {
                pending = playingNow;
                pending.resume = true;
                pending.fresh = false;   // قد تنتهي صلاحية الرابط أثناء الأذان
            }
            finishActivity(REQ_PLAYER);
        }
        if (web != null) {
            web.onResume();
            web.resumeTimers();
        }
        // نفس مفتاح tick كي لا يتكرر الأذان إن استيقظت الصفحة وأطلقته
        js("(function(){try{var p=lp(Date.now()),k='" + key + "',"
                + "k2=p.y+'-'+p.m+'-'+p.d+'-'+k;"
                + "if(adhanOn||lastAdhan===k2)return;lastAdhan=k2;triggerAdhan(NAMES[k]);}"
                + "catch(e){}})()");
        adhanHandler.removeCallbacks(adhanGuard);
        adhanHandler.postDelayed(adhanGuard, 20000);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_FULLSCREEN);

        root = new FrameLayout(this);
        root.setBackgroundColor(0xFF050A18);

        web = new WebView(this);
        web.setBackgroundColor(Color.TRANSPARENT);
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);                 // حفظ الإعدادات (localStorage)
        s.setMediaPlaybackRequiresUserGesture(false); // تشغيل الصوت/الفيديو بدون لمس
        s.setAllowFileAccess(true);
        s.setAllowFileAccessFromFileURLs(true);
        s.setAllowUniversalAccessFromFileURLs(true);  // الطقس والبث من الإنترنت
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setUseWideViewPort(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setTextZoom(100);

        web.addJavascriptInterface(new HomeBridge(), "HomeBridge");

        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                // يجب إزالة الـ WebView الميت وتدميره قبل إعادة التشغيل
                if (view.getParent() instanceof ViewGroup) {
                    ((ViewGroup) view.getParent()).removeView(view);
                }
                view.destroy();
                web = null;
                if (movies != null) {
                    movies.destroy();
                    movies = null;
                }
                recreate();   // إن انهارت عملية العرض نعيد التشغيل بدل الإغلاق
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                String inject = "(function(){"
                        + "if(window.__channelsLoaded)return;"
                        + "window.__channelsLoaded=true;"
                        + "var s=document.createElement('script');"
                        + "s.src='file:///android_asset/channels.js';"
                        + "s.async=false;"
                        + "document.body.appendChild(s);"
                        + "})();";
                view.evaluateJavascript(inject, null);
                injectRemoteQr();
            }

            /** بوسترات TMDB يحمّلها التطبيق نفسه: بعض الأجهزة القديمة لا يثق WebView فيها بشهادة الموقع. */
            @Override
            public android.webkit.WebResourceResponse shouldInterceptRequest(WebView view,
                    android.webkit.WebResourceRequest request) {
                android.net.Uri u = request.getUrl();
                if (u != null && "https".equals(u.getScheme()) && POSTER_HOST.equals(u.getHost())
                        && "GET".equalsIgnoreCase(request.getMethod())) {
                    Poster p = loadPoster(u.toString());
                    if (p != null) {
                        return new android.webkit.WebResourceResponse(p.type, null,
                                new java.io.ByteArrayInputStream(p.data));
                    }
                }
                return super.shouldInterceptRequest(view, request);
            }
        });

        web.loadUrl(START_URL);
        web.requestFocus();
        remoteServer = new RemoteServer(new RemoteServer.Listener() {
            @Override public void onRemoteCommand(final String command, final String value) {
                runOnUiThread(new Runnable() {
                    @Override public void run() { handleRemoteCommand(command, value); }
                });
            }

            @Override public void onRemoteFile(final String name, final String mime, final byte[] data) {
                new Thread(new Runnable() {
                    @Override public void run() { saveAndOpenRemoteFile(name, mime, data); }
                }, "remote-file").start();
            }
        });
        remoteServer.start();
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override public void run() { injectRemoteQr(); }
        }, 1800);
        adhanHandler.postDelayed(adhanWatch, 2000);
    }

    /** يحفظ الملف في مساحة التطبيق ثم يطلب من Android فتحه؛ APK يعرض شاشة التثبيت المعتادة. */
    private void saveAndOpenRemoteFile(String originalName, String mime, byte[] data) {
        if (data == null || data.length == 0 || data.length > 100 * 1024 * 1024) return;
        String name = originalName == null ? "remote-file" : originalName.replaceAll("[^A-Za-z0-9._-]", "_");
        if (name.isEmpty() || name.equals(".") || name.equals("..")) name = "remote-file";
        File dir = new File(getFilesDir(), "remote-files");
        File file = new File(dir, name);
        try {
            if (!dir.exists() && !dir.mkdirs()) return;
            java.io.FileOutputStream out = new java.io.FileOutputStream(file);
            out.write(data);
            out.close();
            String lower = name.toLowerCase(java.util.Locale.ROOT);
            String type = mime == null || mime.isEmpty() ? "application/octet-stream" : mime;
            if (lower.endsWith(".apk")) type = "application/vnd.android.package-archive";
            else if (lower.endsWith(".mp4")) type = "video/mp4";
            else if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) type = "image/jpeg";
            else if (lower.endsWith(".png")) type = "image/png";
            else if (lower.endsWith(".pdf")) type = "application/pdf";
            else if (lower.endsWith(".mp3")) type = "audio/mpeg";
            else if (lower.endsWith(".m3u") || lower.endsWith(".m3u8")) type = "audio/x-mpegurl";
            else if (lower.endsWith(".txt")) type = "text/plain";
            else if (lower.endsWith(".zip")) type = "application/zip";
            final String contentType = type;
            final boolean isApk = lower.endsWith(".apk");
            runOnUiThread(new Runnable() {
                @Override public void run() {
                    try {
                        android.net.Uri uri = androidx.core.content.FileProvider.getUriForFile(
                                MainActivity.this, getPackageName() + ".files", file);
                        Intent view = new Intent(Intent.ACTION_VIEW);
                        view.setDataAndType(uri, contentType);
                        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                                | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                                | Intent.FLAG_ACTIVITY_NEW_TASK);
                        if (android.os.Build.VERSION.SDK_INT >= 16) {
                            view.setClipData(android.content.ClipData.newRawUri(file.getName(), uri));
                        }
                        android.content.pm.PackageManager pm = getPackageManager();
                        if (pm.queryIntentActivities(view, android.content.pm.PackageManager.MATCH_DEFAULT_ONLY).isEmpty()
                                && !"*/*".equals(contentType)) {
                            view.setType("*/*");
                        }
                        if (pm.queryIntentActivities(view, android.content.pm.PackageManager.MATCH_DEFAULT_ONLY).isEmpty()) {
                            toast("تم حفظ الملف، لكن لا يوجد تطبيق مناسب لفتحه: " + file.getName());
                            return;
                        }
                        startActivity(Intent.createChooser(view, isApk ? "تثبيت التطبيق" : "فتح الملف"));
                    } catch (Throwable e) {
                        toast("تم حفظ الملف لكن تعذر فتحه: " + file.getName());
                    }
                }
            });
        } catch (Throwable e) {
            runOnUiThread(new Runnable() {
                @Override public void run() { toast("تعذر حفظ الملف المستلم"); }
            });
        }
    }

    /** يعرض العنوان بشكل ثابت حتى يتمكن المستخدم من قراءته على الشاشة القديمة. */
    private void showRemoteAddress(final String address) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(android.view.Gravity.CENTER_HORIZONTAL);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad / 2, pad, 0);
        TextView hint = new TextView(this);
        hint.setText("صوّر الرمز بكاميرا الهاتف المتصل بنفس Wi‑Fi لفتح الريموت");
        hint.setTextColor(Color.WHITE);
        hint.setTextSize(16);
        hint.setGravity(android.view.Gravity.CENTER);
        box.addView(hint, new LinearLayout.LayoutParams(-1, -2));
        try {
            ImageView qr = new ImageView(this);
            qr.setImageBitmap(makeQrBitmap(address, 560));
            qr.setBackgroundColor(Color.WHITE);
            LinearLayout.LayoutParams qrParams = new LinearLayout.LayoutParams(560, 560);
            qrParams.gravity = android.view.Gravity.CENTER_HORIZONTAL;
            qrParams.topMargin = pad / 2;
            qrParams.bottomMargin = pad / 2;
            box.addView(qr, qrParams);
        } catch (Throwable ignored) {
            hint.setText("تعذر إنشاء رمز الاقتران");
        }
        new AlertDialog.Builder(this)
                .setTitle("اربط الهاتف بالشاشة")
                .setView(box)
                .setPositiveButton("حسناً", null)
                .setCancelable(false)
                .show();
    }

    private Bitmap makeQrBitmap(String value, int size) throws Exception {
        BitMatrix matrix = new MultiFormatWriter().encode(value, BarcodeFormat.QR_CODE, size, size);
        Bitmap bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        for (int y = 0; y < size; y++) {
            for (int x = 0; x < size; x++) {
                bitmap.setPixel(x, y, matrix.get(x, y) ? Color.BLACK : Color.WHITE);
            }
        }
        return bitmap;
    }

    /** يولّد QR صغيراً داخل التطبيق ويضعه في بلاطة الصفحة الرئيسية. */
    private void injectRemoteQr() {
        if (remoteServer == null || web == null) return;
        final String address = remoteServer.url();
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    Bitmap bitmap = makeQrBitmap(address, 420);
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    bitmap.compress(Bitmap.CompressFormat.PNG, 100, out);
                    final String data = "data:image/png;base64," +
                            android.util.Base64.encodeToString(out.toByteArray(), android.util.Base64.NO_WRAP);
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            js("if(window.setRemoteQr)window.setRemoteQr(" + JSONObject.quote(data) + ");");
                        }
                    });
                } catch (Throwable ignored) {
                }
            }
        }, "remote-qr").start();
    }

    /** ينفذ أوامر الريموت على الصفحة، أو يمرر أوامر المشغّل إلى عملية PlayerActivity. */
    private void handleRemoteCommand(String command, String value) {
        if (command == null) return;
        if (playerOpen) {
            Intent i = new Intent(PlayerActivity.ACTION_REMOTE);
            i.setPackage(getPackageName());
            i.putExtra("command", command);
            sendBroadcast(i);
            return;
        }
        if ("text".equals(command)) {
            String text = value == null ? "" : value;
            js("(function(){var e=document.activeElement||document.querySelector('input,textarea');"
                    + "if(!e)return;try{var s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');"
                    + "if(s&&s.set)s.set.call(e," + JSONObject.quote(text) + ");else e.value="
                    + JSONObject.quote(text) + ";}catch(x){e.value=" + JSONObject.quote(text) + ";}"
                    + "e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));"
                    + "e.focus();})()" );
            return;
        }
        if ("mouse".equals(command)) {
            try {
                String[] xy = (value == null ? "0,0" : value).split(",");
                float dx = Float.parseFloat(xy[0]), dy = Float.parseFloat(xy[1]);
                js("if(window.remotePointer)remotePointer(" + dx + "," + dy + ",false);");
            } catch (Throwable ignored) {
            }
            return;
        }
        if ("home".equals(command)) {
            js("if(window.remoteHome)remoteHome();");
            return;
        }
        int key = remoteKey(command);
        if (key == -1) return;
        if ("back".equals(command)) {
            js("if(window.remoteBack)remoteBack();");
            return;
        }
        if ("menu".equals(command)) {
            js("if(window.remoteMenu)remoteMenu();");
            return;
        }
        js("if(window.remoteKey)window.remoteKey(" + JSONObject.quote(command) + ");");
    }

    private int remoteKey(String command) {
        if ("up".equals(command)) return KeyEvent.KEYCODE_DPAD_UP;
        if ("down".equals(command)) return KeyEvent.KEYCODE_DPAD_DOWN;
        if ("left".equals(command)) return KeyEvent.KEYCODE_DPAD_LEFT;
        if ("right".equals(command)) return KeyEvent.KEYCODE_DPAD_RIGHT;
        if ("ok".equals(command)) return KeyEvent.KEYCODE_DPAD_CENTER;
        if ("play".equals(command)) return KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE;
        if ("menu".equals(command)) return KeyEvent.KEYCODE_MENU;
        if ("seekback".equals(command)) return KeyEvent.KEYCODE_MEDIA_REWIND;
        if ("seekforward".equals(command)) return KeyEvent.KEYCODE_MEDIA_FAST_FORWARD;
        return -1;
    }

    /** يفتح أول لانشر في الجهاز غير هذا التطبيق. إن لم يوجد يبقى التطبيق ظاهراً. */
    private void openOtherHome() {
        try {
            Intent probe = new Intent(Intent.ACTION_MAIN);
            probe.addCategory(Intent.CATEGORY_HOME);
            List<ResolveInfo> list = getPackageManager().queryIntentActivities(probe, 0);
            for (ResolveInfo ri : list) {
                if (ri.activityInfo == null || getPackageName().equals(ri.activityInfo.packageName)) {
                    continue;
                }
                if ("com.android.settings".equals(ri.activityInfo.packageName)) {
                    continue;   // شاشة احتياطية للنظام وليست لانشر
                }
                Intent go = new Intent(Intent.ACTION_MAIN);
                go.addCategory(Intent.CATEGORY_HOME);
                go.setClassName(ri.activityInfo.packageName, ri.activityInfo.name);
                go.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(go);
                return;
            }
        } catch (Exception ignored) {
        }
    }

    // ---------- تشغيل من رابط (مستخرج الروابط + links.json) ----------

    private LinkExtractor extractor;
    private AlertDialog extractDialog;

    /** ملفات channels/ تُقرأ من GitHub عند كل فتح (فلا حاجة لإعادة البناء)، وإلا من آخر نسخة محفوظة، وإلا من النسخة المرفقة. */
    private static final String[] CHANNELS_URLS = {
            "https://raw.githubusercontent.com/lolomiq2024-collab/azan/final/channels/",
            "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/",
            "https://raw.githubusercontent.com/lolomiq2024-collab/azan/extractor-player/channels/"
    };

    private String loadRemote(String file, String key, boolean isObject) {
        SharedPreferences sp = getSharedPreferences("extract", MODE_PRIVATE);
        for (String base : CHANNELS_URLS) {
            try {
                String txt = new HomeBridge().httpGet(base + file);
                if (txt != null) {
                    // يتأكد أن الملف صالح قبل حفظه
                    if (isObject) new org.json.JSONObject(txt); else new JSONArray(txt);
                    sp.edit().putString(key, txt).apply();
                    return txt;
                }
            } catch (Throwable ignored) {
            }
        }
        String cached = sp.getString(key, null);
        if (cached != null) return cached;
        try (java.io.InputStream in = getAssets().open(file)) {
            java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toString("UTF-8");
        } catch (Exception e) {
            return isObject ? "{}" : "[]";
        }
    }

    /** يوحّد الرابط لفك ترميز %XX وتوحيد حالة الأحرف للمقارنة الدقيقة. */
    private static String normalizeForMatch(String url) {
        if (url == null) return "";
        String s = url.trim();
        try {
            s = URLDecoder.decode(s, "UTF-8");
        } catch (Exception ignored) {
        }
        return s.toLowerCase(java.util.Locale.ROOT);
    }

    /** رابط مباشر محفوظ في links.json أو links_fast.json مع ما يلزم لتشغيله. */
    private static final class CachedLink {
        String url;
        String referer = "";
        String userAgent = "";
        /** انتهاء صلاحية الرابط بالمللي ثانية، أو 0 إن لم يُعرف. */
        long expiryMs = 0;
        /** updated_at الخاص بالرابط (ثم ختم الملف كاحتياط). */
        String stamp = "";
    }

    /** يُعدّ الرابط منتهياً إن بقي على صلاحيته أقل من هذه المدة. */
    private static final long LINK_EXPIRY_MARGIN_MS = 120000;
    private static String queryParameterIgnoreCase(String url, String wanted) {
        try {
            String query = Uri.parse(url).getEncodedQuery();
            if (query == null) return null;
            for (String part : query.split("[&;]")) {
                int equals = part.indexOf('=');
                if (equals < 0) continue;
                String key = Uri.decode(part.substring(0, equals));
                if (wanted.equalsIgnoreCase(key)) {
                    return Uri.decode(part.substring(equals + 1));
                }
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static long parseLongOrZero(String value) {
        try { return value == null ? 0 : Long.parseLong(value.trim()); }
        catch (NumberFormatException ignored) { return 0; }
    }

    private static long epochToMillis(long value) {
        if (value >= 1000000000000L) return value;
        if (value >= 1000000000L && value <= Long.MAX_VALUE / 1000L) return value * 1000L;
        return 0;
    }

    /** يدعم توقيع s+e، وأوقات الانتهاء المطلقة، وAWS X-Amz، وtms. */
    private static long linkExpiryMs(String url) {
        if (url == null) return 0;
        long signedAt = parseLongOrZero(queryParameterIgnoreCase(url, "s"));
        long expires = parseLongOrZero(queryParameterIgnoreCase(url, "e"));
        if (signedAt >= 1000000000L && expires > 0) {
            long absolute = epochToMillis(expires);
            if (absolute > 0) return absolute;
            if (signedAt <= Long.MAX_VALUE - expires) return epochToMillis(signedAt + expires);
        }

        for (String key : new String[] {"expires", "expire", "exp", "expiry", "e", "tms"}) {
            long absolute = epochToMillis(parseLongOrZero(queryParameterIgnoreCase(url, key)));
            if (absolute > 0) return absolute;
        }

        String amzDate = queryParameterIgnoreCase(url, "X-Amz-Date");
        long amzSeconds = parseLongOrZero(queryParameterIgnoreCase(url, "X-Amz-Expires"));
        if (amzDate != null && amzSeconds > 0 && amzSeconds <= Long.MAX_VALUE / 1000L) {
            try {
                java.text.SimpleDateFormat format = new java.text.SimpleDateFormat(
                        "yyyyMMdd'T'HHmmss'Z'", java.util.Locale.US);
                format.setTimeZone(java.util.TimeZone.getTimeZone("UTC"));
                java.util.Date parsed = format.parse(amzDate);
                if (parsed != null && parsed.getTime() <= Long.MAX_VALUE - amzSeconds * 1000L) {
                    return parsed.getTime() + amzSeconds * 1000L;
                }
            } catch (Throwable ignored) {
            }
        }
        return 0;
    }

    /**
     * يتحقق من أن الرابط المحفوظ يعيد ملف فيديو فعلياً، لا صفحة HTML منتهية.
     * بعض خوادم الفيديو تستخدم روابط مؤقتة بلا معامل expires، لذلك لا يكفي
     * الاعتماد على تحليل query string وحده.
     */
    private static boolean isCachedVideoAlive(CachedLink link) {
        if (link == null || link.url == null || link.url.isEmpty()) return false;
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(link.url).openConnection();
            c.setConnectTimeout(6000);
            c.setReadTimeout(6000);
            c.setInstanceFollowRedirects(true);
            c.setRequestMethod("GET");
            c.setRequestProperty("Range", "bytes=0-1023");
            c.setRequestProperty("User-Agent", link.userAgent.isEmpty()
                    ? "Mozilla/5.0 (Linux; Android 10) AzanHome" : link.userAgent);
            if (!link.referer.isEmpty()) c.setRequestProperty("Referer", link.referer);
            int code = c.getResponseCode();
            String type = c.getContentType();
            if (code != HttpURLConnection.HTTP_OK && code != HttpURLConnection.HTTP_PARTIAL) return false;
            if (type == null) return false;
            String lower = type.toLowerCase(java.util.Locale.ROOT);
            return lower.startsWith("video/")
                    || lower.contains("application/octet-stream")
                    || lower.contains("application/vnd.apple.mpegurl")
                    || lower.contains("application/x-mpegurl");
        } catch (Throwable ignored) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** نص الملف المحفوظ من آخر تحديث ناجح، وإلا النسخة المرفقة، وإلا null. لا يستخدم الشبكة. */
    private String readCachedLinks(String key, String file) {
        SharedPreferences sp = getSharedPreferences("extract", MODE_PRIVATE);
        String raw = sp.getString(key, null);
        if (raw != null && !raw.isEmpty()) return raw;
        try (java.io.InputStream in = getAssets().open(file)) {
            java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toString("UTF-8");
        } catch (Exception e) {
            return null;
        }
    }

    /** يبحث في نص ملف links عن حلقة صفحتها pageUrl. يعيد null إن لم يجد رابطاً مباشراً صالح الشكل. */
    private CachedLink findInLinksJson(String raw, String pageUrl) {
        if (raw == null || raw.isEmpty()) return null;
        try {
            JSONObject rootObj = new JSONObject(raw);
            JSONObject items = rootObj.optJSONObject("items");
            if (items == null) return null;
            String targetExact = pageUrl.trim();
            String targetNorm = normalizeForMatch(pageUrl);
            Iterator<String> keys = items.keys();
            while (keys.hasNext()) {
                String k = keys.next();
                JSONObject entry = items.optJSONObject(k);
                if (entry == null) continue;
                String epUrl = entry.optString("page_url", "").trim();
                if (epUrl.isEmpty()) continue;
                if (!epUrl.equals(targetExact) && !normalizeForMatch(epUrl).equals(targetNorm)) continue;
                String directUrl = entry.optString("direct_url", "").trim();
                if (!directUrl.startsWith("http://") && !directUrl.startsWith("https://")) continue;
                CachedLink c = new CachedLink();
                c.url = directUrl;
                c.referer = entry.optString("referer", "").trim();
                c.userAgent = entry.optString("user_agent", "").trim();
                c.expiryMs = linkExpiryMs(directUrl);
                c.stamp = entry.optString("updated_at", rootObj.optString("updated_at", ""));
                return c;
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    /**
     * أفضل رابط محفوظ للصفحة من links_fast.json وlinks.json.
     * المنتهي يُتجاهل، فيعيد null (استخراج حي). عند وجود الاثنين يُفضَّل الأبعد انتهاءً،
     * وعند غياب وقت الانتهاء الأحدث updated_at، وعند التعادل السريع.
     */
    private CachedLink findCachedLink(String pageUrl) {
        if (pageUrl == null || pageUrl.isEmpty()) return null;
        CachedLink fast = findInLinksJson(readCachedLinks("links_fast", "links_fast.json"), pageUrl);
        CachedLink slow = findInLinksJson(readCachedLinks("links", "links.json"), pageUrl);
        long now = System.currentTimeMillis();
        if (fast != null && fast.expiryMs > 0 && fast.expiryMs - LINK_EXPIRY_MARGIN_MS < now) fast = null;
        if (slow != null && slow.expiryMs > 0 && slow.expiryMs - LINK_EXPIRY_MARGIN_MS < now) slow = null;
        if (fast == null) return slow;
        if (slow == null) return fast;
        if (fast.expiryMs > 0 && slow.expiryMs > 0) return slow.expiryMs > fast.expiryMs ? slow : fast;
        return slow.stamp.compareTo(fast.stamp) > 0 ? slow : fast;
    }

    /** يحدّث links.json وlinks_fast.json من GitHub (بالتوازي، وبحدّ أقصى نحو 10 ثوانٍ). يُستدعى خارج خيط الواجهة. */
    private void refreshLinksNow() {
        Thread a = new Thread(() -> loadRemote("links.json", "links", true));
        Thread b = new Thread(() -> loadRemote("links_fast.json", "links_fast", true));
        a.start();
        b.start();
        long end = SystemClock.elapsedRealtime() + 10000;
        try {
            a.join(Math.max(1, end - SystemClock.elapsedRealtime()));
            b.join(Math.max(1, end - SystemClock.elapsedRealtime()));
        } catch (InterruptedException ignored) {
        }
    }

    /** true أثناء تحديث الملفات قبل التشغيل، كي لا يبدأ تشغيلان معاً. */
    private boolean playPreparing = false;

    /**
     * يحدّث الملفين ثم يجرّب الرابط المحفوظ (مع Referer) لتشغيل فوري.
     * إن غاب أو انتهت صلاحيته يذهب للاستخراج المباشر، وإن فشل أثناء التشغيل يستخرج المشغّل من جديد.
     */
    private void playWithDirectFallback(final String pageUrl, final String title, final int maxHeight) {
        if (playPreparing) return;
        lastFallbackUrl = pageUrl;
        lastFallbackTitle = title;
        lastFallbackMaxHeight = maxHeight;
        usedCachedDirectUrl = false;
        playPreparing = true;
        toast("جارٍ تجهيز الحلقة…");
        new Thread(() -> {
            CachedLink found = null;
            try {
                refreshLinksNow();
                found = findCachedLink(pageUrl);
                if (found != null && !isCachedVideoAlive(found)) {
                    // الرابط قد يبدو دائماً لأنه بلا expires، لكن الخادم قد يعيد HTML.
                    found = null;
                }
            } catch (Throwable ignored) {
            }
            final CachedLink link = found;
            runOnUiThread(() -> {
                playPreparing = false;
                if (web == null || extractor != null || playerOpen || adhanActive) return;
                if (link == null) {
                    startExtract(pageUrl, title, maxHeight);
                    return;
                }
                usedCachedDirectUrl = true;
                JSONObject entry = new JSONObject();
                try {
                    entry.put("url", link.url);
                    if (!link.referer.isEmpty()) entry.put("referer", link.referer);
                    if (!link.userAgent.isEmpty()) entry.put("user_agent", link.userAgent);
                } catch (org.json.JSONException ignored) {
                }
                JSONArray arr = new JSONArray();
                arr.put(entry.toString());
                String host = Uri.parse(pageUrl).getHost();
                openPlayer(new Playback(title != null ? title : (host == null ? "فيديو" : host),
                        arr.toString(), true, maxHeight, pageUrl));
            });
        }).start();
    }

    // ---------- بوسترات TMDB ----------

    private static final String POSTER_HOST = "image.tmdb.org";

    private static final class Poster {
        final byte[] data;
        final String type;

        Poster(byte[] data, String type) {
            this.data = data;
            this.type = type;
        }
    }

    private final android.util.LruCache<String, Poster> posterCache =
            new android.util.LruCache<String, Poster>(4 * 1024 * 1024) {
                @Override
                protected int sizeOf(String key, Poster value) {
                    return value.data.length;
                }
            };

    /**
     * يحمّل البوستر بالاتصال نفسه الذي تُحمَّل به القوائم (مع جذور ISRG الإضافية).
     * إن رفض الجهاز شهادة الموقع تُعاد المحاولة بقبولها لهذا المضيف وحده (صور عامة).
     */
    private Poster loadPoster(String url) {
        Poster cached = posterCache.get(url);
        if (cached != null) return cached;
        for (int attempt = 0; attempt < 2; attempt++) {
            java.net.HttpURLConnection c = null;
            try {
                c = (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
                if (attempt == 0) {
                    Tls.apply(this, c);
                } else if (c instanceof javax.net.ssl.HttpsURLConnection) {
                    javax.net.ssl.HttpsURLConnection h = (javax.net.ssl.HttpsURLConnection) c;
                    javax.net.ssl.SSLContext ctx = javax.net.ssl.SSLContext.getInstance("TLS");
                    ctx.init(null, new javax.net.ssl.TrustManager[]{new javax.net.ssl.X509TrustManager() {
                        @Override
                        public void checkClientTrusted(java.security.cert.X509Certificate[] chain, String type) {
                        }

                        @Override
                        public void checkServerTrusted(java.security.cert.X509Certificate[] chain, String type) {
                        }

                        @Override
                        public java.security.cert.X509Certificate[] getAcceptedIssuers() {
                            return new java.security.cert.X509Certificate[0];
                        }
                    }}, null);
                    h.setSSLSocketFactory(ctx.getSocketFactory());
                    h.setHostnameVerifier((host, session) -> POSTER_HOST.equals(host));
                }
                c.setConnectTimeout(8000);
                c.setReadTimeout(15000);
                c.setInstanceFollowRedirects(true);
                c.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 10) AzanHome");
                if (c.getResponseCode() != 200) return null;
                java.io.InputStream in = c.getInputStream();
                java.io.ByteArrayOutputStream bo = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                int total = 0;
                while ((n = in.read(buf)) > 0 && total < 3000000) {
                    bo.write(buf, 0, n);
                    total += n;
                }
                in.close();
                String type = c.getContentType();
                if (type == null || !type.startsWith("image/")) type = "image/jpeg";
                int semi = type.indexOf(';');
                if (semi > 0) type = type.substring(0, semi);
                Poster p = new Poster(bo.toByteArray(), type);
                posterCache.put(url, p);
                return p;
            } catch (javax.net.ssl.SSLException e) {
                // رفض الجهاز الشهادة: تُجرَّب الطريقة الثانية
            } catch (Throwable t) {
                return null;
            } finally {
                if (c != null) c.disconnect();
            }
        }
        return null;
    }

    /** نص آمن للإدراج داخل JavaScript (محركات WebView القديمة ترفض U+2028 و U+2029 داخل النصوص). */
    private static String jsString(String s) {
        return org.json.JSONObject.quote(s)
                .replace(String.valueOf((char) 0x2028), "\u2028")
                .replace(String.valueOf((char) 0x2029), "\u2029");
    }

    /** نافذة إدخال رابط صفحة الفيديو. تُملأ تلقائياً بآخر رابط أو بما في الحافظة. */
    private void askExtractUrl() {
        if (extractor != null || playerOpen || adhanActive) return;
        SharedPreferences sp = getSharedPreferences("extract", MODE_PRIVATE);
        String initial = sp.getString("last", "");
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip().getItemCount() > 0) {
                CharSequence c = cm.getPrimaryClip().getItemAt(0).getText();
                if (c != null && c.toString().trim().startsWith("http")) initial = c.toString().trim();
            }
        } catch (Throwable ignored) {
        }
        final EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("https://...");
        input.setText(initial);
        input.setSelection(input.getText().length());
        input.setTextDirection(View.TEXT_DIRECTION_LTR);
        final AlertDialog d = new AlertDialog.Builder(this)
                .setTitle("تشغيل من رابط صفحة")
                .setMessage("الصق رابط صفحة الفيديو، وسيُستخرج رابط البث ويُشغَّل")
                .setView(input)
                .setPositiveButton("تشغيل", null)
                .setNegativeButton("إلغاء", null)
                .create();
        d.setOnShowListener(x -> d.getButton(DialogInterface.BUTTON_POSITIVE).setOnClickListener(v -> {
            String u = input.getText().toString().trim();
            if (!u.startsWith("http://") && !u.startsWith("https://")) {
                toast("أدخل رابطاً يبدأ بـ http أو https");
                return;
            }
            sp.edit().putString("last", u).apply();
            d.dismiss();
            startExtract(u, null);
        }));
        d.show();
    }

    /** أعلى ارتفاع للفيديو في بلاطة series (720 أو 480 أو 360 حسب الشاشة). */
    private static final int SERIES_MAX_HEIGHT = 720;

    private void startExtract(final String pageUrl, final String title) {
        startExtract(pageUrl, title, 0);
    }

    private void startExtract(final String pageUrl, final String title, final int maxHeight) {
        startExtract(pageUrl, title, maxHeight, false);
    }

    /** maxHeight > 0: يُفضَّل الرابط الأعلى جودة دون هذا الارتفاع، ويُحدَّد به سقف المشغّل. */
    private void startExtract(final String pageUrl, final String title, final int maxHeight,
            final boolean resume) {
        if (web == null) return;
        extractDialog = new AlertDialog.Builder(this)
                .setTitle("جارٍ استخراج رابط الفيديو")
                .setMessage("قد يستغرق حتى دقيقة…")
                .setNegativeButton("إلغاء", (dlg, w) -> {
                    if (extractor != null) extractor.cancel();
                    extractor = null;
                })
                .setCancelable(false)
                .create();
        extractDialog.show();
        extractor = new LinkExtractor(this, root, pageUrl, maxHeight, (entries, status) -> {
            extractor = null;
            if (extractDialog != null) {
                extractDialog.dismiss();
                extractDialog = null;
            }
            if (entries.isEmpty()) {
                toast("تعذّر العثور على رابط فيديو: " + status);
                return;
            }
            String host = Uri.parse(pageUrl).getHost();
            Playback p = new Playback(title != null ? title : (host == null ? "فيديو" : host),
                    new JSONArray(entries).toString(), true, maxHeight, pageUrl);
            p.resume = resume;
            p.fresh = true;
            openPlayer(p);
        });
        extractor.start();
    }

    private void showMovies() {
        if (movies != null || adhanActive || web == null) return;
        movies = new MoviesPanel(this, () -> {
            if (movies != null) root.removeView(movies.view());
            movies = null;
            pageFocus(true);
        });
        pageFocus(false);
        root.addView(movies.view(), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        movies.focus();
    }

    /** يمنع الريموت من الانتقال إلى الصفحة المغطاة، ويعيده إليها عند الأذان أو الإغلاق. */
    private void pageFocus(boolean on) {
        if (web == null) return;
        web.setFocusable(on);
        web.setFocusableInTouchMode(on);
        if (on) web.requestFocus();
    }

    /** ما يلزم لإعادة فتح المشغّل بعد الأذان. */
    private static final class Playback {
        final String title;
        final String urls;
        final boolean nativeOnly;
        final int maxHeight;
        /** صفحة الفيديو في «تشغيل من رابط»، أو null للبث المباشر. */
        final String pageUrl;
        /** يتابع من الموضع المحفوظ. */
        boolean resume;
        /** الروابط مستخرجة الآن، فلا يُعاد استخراجها إن فشلت (يمنع التكرار بلا نهاية). */
        boolean fresh;
        /** ترويسات HTTP (مثل Referer و User-Agent) بصيغة JSON. */
        String headersJson;

        Playback(String title, String urls, boolean nativeOnly, int maxHeight, String pageUrl) {
            this.title = title;
            this.urls = urls;
            this.nativeOnly = nativeOnly;
            this.maxHeight = maxHeight;
            this.pageUrl = pageUrl;
        }
    }

    private void openPlayer(String title, String urlsJson) {
        openPlayerWithHeaders(title, urlsJson, null);
    }

    private void openPlayerWithHeaders(String title, String urlsJson, String headersJson) {
        Playback p = new Playback(title, urlsJson, false, 0, null);
        p.headersJson = headersJson;
        openPlayer(p);
    }

    private void openPlayer(Playback p) {
        if (playerOpen) return;
        // جهز الرابط أثناء الأذان: يُفتح بعد انتهائه
        if (adhanActive) {
            pending = p;
            return;
        }
        Intent i = new Intent(this, PlayerActivity.class);
        i.putExtra(PlayerActivity.EXTRA_TITLE, p.title);
        i.putExtra(PlayerActivity.EXTRA_URLS, p.urls);
        if (p.headersJson != null && !p.headersJson.isEmpty()) {
            i.putExtra(PlayerActivity.EXTRA_HEADERS, p.headersJson);
        }
        i.putExtra(PlayerActivity.EXTRA_NATIVE_ONLY, p.nativeOnly);
        if (p.maxHeight > 0) i.putExtra(PlayerActivity.EXTRA_MAX_HEIGHT, p.maxHeight);
        i.putExtra(PlayerActivity.EXTRA_RESUME, p.resume);
        i.putExtra(PlayerActivity.EXTRA_CAN_REEXTRACT, !p.fresh && p.pageUrl != null);
        try {
            startActivityForResult(i, REQ_PLAYER);
            playerOpen = true;
            playingNow = p;
        } catch (Exception e) {
            toast("تعذّر فتح المشغّل");
        }
    }

    /** يعيد فتح القناة أو الفيلم الذي أغلقه الأذان. */
    private void resumePending() {
        if (pending == null || adhanActive) return;
        // المشغّل السابق لم يُغلق بعد: تُعاد المحاولة من onResume
        if (playerOpen) return;
        Playback p = pending;
        pending = null;
        openPlayer(p);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_PLAYER) {
            if (resultCode == PlayerActivity.RESULT_USE_WEB) {
                if (usedCachedDirectUrl && lastFallbackUrl != null) {
                    usedCachedDirectUrl = false;
                    startExtract(lastFallbackUrl, lastFallbackTitle, lastFallbackMaxHeight);
                    return;
                }
                String error = data == null ? null : data.getStringExtra(PlayerActivity.EXTRA_ERROR);
                if (error != null && !error.isEmpty()) {
                    toast("المشغّل المدمج: " + error + "\nجارٍ تجربة WebView");
                }
                js("if(window.nativeVideoFallback){nativeVideoFallback();}");
            } else if (resultCode == PlayerActivity.RESULT_REEXTRACT
                    && playingNow != null && playingNow.pageUrl != null) {
                // انتهت صلاحية الرابط أثناء الأذان: يُستخرج من جديد ويُتابَع الفيلم
                startExtract(playingNow.pageUrl, playingNow.title, playingNow.maxHeight, playingNow.resume);
            }
        } else if (requestCode == REQ_HOME_ROLE) {
            // بعض الأجهزة ترفض الطلب فوراً دون عرض أي نافذة: نفتح الإعدادات
            if (!isDefaultHome() && SystemClock.elapsedRealtime() - roleAskedAt < 1000) {
                openHomeSettings();
            }
        }
    }

    private boolean isDefaultHome() {
        Intent probe = new Intent(Intent.ACTION_MAIN);
        probe.addCategory(Intent.CATEGORY_HOME);
        ResolveInfo ri = getPackageManager()
                .resolveActivity(probe, PackageManager.MATCH_DEFAULT_ONLY);
        return ri != null && ri.activityInfo != null
                && getPackageName().equals(ri.activityInfo.packageName);
    }

    /** يطلب من النظام جعل التطبيق هو الشاشة الرئيسية. */
    private void requestDefaultHome() {
        if (isDefaultHome()) {
            toast("التطبيق هو اللانشر الرئيسي بالفعل");
            return;
        }
        if (Build.VERSION.SDK_INT >= 29) {
            try {
                RoleManager rm = (RoleManager) getSystemService(ROLE_SERVICE);
                if (rm != null && rm.isRoleAvailable(RoleManager.ROLE_HOME)
                        && !rm.isRoleHeld(RoleManager.ROLE_HOME)) {
                    roleAskedAt = SystemClock.elapsedRealtime();
                    startActivityForResult(
                            rm.createRequestRoleIntent(RoleManager.ROLE_HOME), REQ_HOME_ROLE);
                    return;
                }
            } catch (Exception ignored) {
            }
        }
        openHomeSettings();
    }

    private void openHomeSettings() {
        try {
            startActivity(new Intent(Settings.ACTION_HOME_SETTINGS));
        } catch (Exception e) {
            toast("هذا الجهاز لا يسمح بتغيير اللانشر من الإعدادات");
        }
    }

    /** إذن "العرض فوق التطبيقات" اللازم للتشغيل عند الإقلاع على أندرويد 10 فما فوق. */
    private void requestOverlayPermission() {
        if (Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this)) {
            toast("الإذن مفعّل");
            return;
        }
        try {
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName())));
        } catch (Exception e) {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION));
            } catch (Exception e2) {
                toast("فعّل الإذن من: الإعدادات ▸ التطبيقات ▸ العرض فوق التطبيقات");
            }
        }
    }

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    private void js(String code) {
        if (web != null) web.evaluateJavascript(code, null);
    }

    private void immersive() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            immersive();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        immersive();
        if (web != null) {
            web.onResume();
        }
        if (movies != null) movies.onResume();
        // العودة من المشغّل. لا نعتمد على onActivityResult: لا يصل دائماً إن ماتت العملية
        if (playerOpen) {
            playerOpen = false;
            // بقاء العلامة يعني أن المشغّل انهار (ويقرأها هو في المرة القادمة)
            if (new File(getFilesDir(), PlayerActivity.CRASH_MARKER).exists()) {
                if (usedCachedDirectUrl && lastFallbackUrl != null) {
                    usedCachedDirectUrl = false;
                    startExtract(lastFallbackUrl, lastFallbackTitle, lastFallbackMaxHeight);
                    return;
                }
                toast("توقف المشغّل المدمج، جارٍ تجربة WebView");
                js("if(window.nativeVideoCrashed){nativeVideoCrashed();}");
            }
        }
        // انتهى الأذان قبل أن يُغلق المشغّل
        resumePending();
        // تحديث حالة صفوف الإعدادات بعد العودة من إعدادات النظام
        js("if(typeof scr!=='undefined'&&scr==='settings'){renderSettings();}");
    }

    @Override
    protected void onPause() {
        if (movies != null) movies.onPause();
        super.onPause();
    }

    /** زر الرجوع يُمرَّر للصفحة ولا يغلق التطبيق (وضع كشك). */
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        // «أفلام ومسلسلات» مفتوحة (ولا أذان الآن): الأزرار لها
        if (movies != null && !movies.isHeld()) {
            if (e.getKeyCode() == KeyEvent.KEYCODE_BACK) {
                if (e.getAction() == KeyEvent.ACTION_UP) movies.back();
                return true;
            }
            if (movies.handleKey(e)) return true;
            if (e.getKeyCode() == KeyEvent.KEYCODE_MENU) return true;
            return super.dispatchKeyEvent(e);
        }
        if (e.getKeyCode() == KeyEvent.KEYCODE_BACK) {
            if (e.getAction() == KeyEvent.ACTION_UP && web != null) {
                web.evaluateJavascript(
                        "if(document.onkeydown){document.onkeydown({keyCode:27,preventDefault:function(){}});}",
                        null);
            }
            return true;
        }
        if (e.getKeyCode() == KeyEvent.KEYCODE_MENU) {
            if (e.getAction() == KeyEvent.ACTION_UP) {
                js("if(window.onMenuKey){onMenuKey();}");
            }
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    @Override
    public void onBackPressed() {
        // لا شيء
    }

    @Override
    protected void onDestroy() {
        adhanHandler.removeCallbacksAndMessages(null);
        if (remoteServer != null) {
            remoteServer.stop();
            remoteServer = null;
        }
        if (movies != null) {
            movies.destroy();
            movies = null;
        }
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
