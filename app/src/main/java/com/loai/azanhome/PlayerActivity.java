package com.loai.azanhome;

import android.app.Activity;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;

import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.datasource.okhttp.OkHttpDataSource;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.exoplayer.DefaultRenderersFactory;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.mediacodec.MediaCodecInfo;
import androidx.media3.exoplayer.mediacodec.MediaCodecUtil;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import javax.net.ssl.SSLException;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * مشغّل البث المباشر. يعمل في عملية مستقلة (android:process=":player")
 * فإذا انهار فك ترميز إحدى القنوات تُغلق هذه الشاشة وحدها ويبقى اللانشر يعمل.
 * الرابط الذي سبّب انهياراً يُؤخَّر في المرة التالية ويُجرَّب بفك ترميز برمجي.
 */
public class PlayerActivity extends Activity {

    static final String EXTRA_TITLE = "title";
    static final String EXTRA_URLS = "urls";
    static final String EXTRA_HEADERS = "headers";
    /** نتيجة: فلتشغّل الصفحة القناة بمشغّل WebView (بعد الفشل أو بطلب المستخدم). */
    static final int RESULT_USE_WEB = RESULT_FIRST_USER;
    static final String EXTRA_ERROR = "error";
    /** «تشغيل من رابط»: المشغّل المدمج وحده، بلا رجوع إلى WebView. */
    static final String EXTRA_NATIVE_ONLY = "native_only";
    /** أعلى ارتفاع للفيديو بالبكسل (الافتراضي 480). تحدده بلاطة series للشاشات القديمة. */
    static final String EXTRA_MAX_HEIGHT = "max_height";
    /** متابعة الفيديو من الموضع المحفوظ (بعد أن أغلقه الأذان). */
    static final String EXTRA_RESUME = "resume";
    /** إن فشل الرابط عند المتابعة: يمكن طلب استخراجه من الصفحة من جديد. */
    static final String EXTRA_CAN_REEXTRACT = "can_reextract";
    /** نتيجة: انتهت صلاحية الرابط، فليُستخرج من جديد ثم يُتابَع الفيديو. */
    static final int RESULT_REEXTRACT = RESULT_FIRST_USER + 1;
    /** نتيجة: اكتمل الفيلم أو الحلقة بنجاح. */
    static final int RESULT_WATCHED = RESULT_FIRST_USER + 2;
    static final String EXTRA_WATCH_KEY = "watch_key";
    private static final String RESUME_TITLE = "resume_title";
    private static final String RESUME_MS = "resume_ms";
    /** ملف يبقى موجوداً إن انهارت عملية المشغّل أثناء التشغيل، ومحتواه الرابط. */
    static final String CRASH_MARKER = "playing.url";

    private static final String TAG = "AzanPlayer";
    private static final String PREFS = "player";
    private static final long STALL_MS = 15000;
    /** مهلة التحميل في «تشغيل من رابط» (VOD وseries): خوادمها أبطأ، ويُعاد التحميل بعد كل تقديم أو ترجيع. */
    private static final long STALL_VIDEO_MS = 60000;
    /** خطوة التقديم والترجيع، وأقل فاصل بين خطوتين عند الضغط المطوّل. */
    private static final long SEEK_STEP_MS = 10000;
    private static final long SEEK_REPEAT_MS = 400;
    /** يفصل الرابط عن ترويساته: url|hdr:ua=..&ref=.. */
    private static final String HDR = "|hdr:";
    private static final String USER_AGENT = "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
            + "(KHTML, like Gecko) Chrome/120.0 Safari/537.36";
    /** مفتاح جديد كي تُمسح علامات الانهيار القديمة. */
    private static final String CRASHED_KEY = "crashed_v3";
    /** مهلة قبل بدء التشغيل حتى تستقر الشاشة الرئيسية في الخلفية. */
    private static final long START_DELAY_MS = 1200;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final List<String> urls = new ArrayList<>();
    private final Map<String, Map<String, String>> urlHeadersMap = new HashMap<>();
    private final Map<String, String> defaultExtraHeaders = new HashMap<>();
    private final Set<String> crashed = new HashSet<>();

    private FrameLayout root;
    private SurfaceView surface;
    private TextView status;
    private ExoPlayer player;
    private SharedPreferences prefs;
    private String title = "";
    private int index = 0;
    private boolean asHls = false;
    private boolean nativeOnly = false;
    private int maxHeight = 480;
    private boolean dead = false;
    private boolean sslFailed = false;
    private long lastSeekAt = 0;
    /** موضع الفيديو (غير الحي) الذي يبدأ منه التشغيل التالي. */
    private long positionMs = 0;
    /** رابط مستخرج قديم لم يعمل بعد: عند فشله يُستخرج من جديد. */
    private boolean reextractIfFails = false;
    private boolean videoEnded = false;
    /** رمز آخر خطأ، يظهر في رسالة الفشل لمعرفة السبب. */
    private String lastError = "";
    /** وضع متساهل مع شهادات HTTPS (للأجهزة القديمة التي تنقصها شهادات الجذر). يُفعَّل عند أول خطأ SSL ويُلغى عند إغلاق المشغّل. */
    private boolean lenient = false;
    private SSLSocketFactory prevFactory;
    private HostnameVerifier prevVerifier;

    private final Runnable stall = () -> {
        lastError = "TIMEOUT";
        next();
    };
    private final Runnable advance = this::advance;
    private final Runnable start = () -> open(0);

    /** شريط التقدم (الأفلام والمسلسلات فقط). */
    private static final int BAR_MAX = 1000;
    private static final long BAR_HIDE_MS = 5000;
    /** ينتظر توقف الضغط قبل القفز، كي لا يعاد التحميل بعد كل خطوة. */
    private static final long SCRUB_COMMIT_MS = 700;
    private LinearLayout bar;
    private SeekBar seek;
    private TextView barPosition;
    private TextView barDuration;
    /** الموضع المختار ولم يُنفَّذ بعد، أو ‎-1. */
    private long scrubMs = -1;
    private long barShownAt = 0;
    private boolean dragging = false;

    private final Runnable commitScrub = this::commitScrub;
    private final Runnable barTick = new Runnable() {
        @Override
        public void run() {
            if (bar == null || bar.getVisibility() != View.VISIBLE) return;
            boolean idle = scrubMs < 0 && !dragging && player != null && player.getPlayWhenReady()
                    && android.os.SystemClock.uptimeMillis() - barShownAt >= BAR_HIDE_MS;
            if (idle || !canSeek()) {
                bar.setVisibility(View.GONE);
                return;
            }
            updateBar();
            ui.postDelayed(this, 500);
        }
    };
    private final Runnable hideStatus = () -> status.setVisibility(View.GONE);

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // أعاد النظام إنشاء الشاشة بعد موت العملية: لا نعيد تشغيل ما أسقطها
        if (savedInstanceState != null) {
            finish();
            return;
        }
        // خطأ غير متوقع: أغلق عملية المشغّل بهدوء دون نافذة "توقف التطبيق"
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            Log.e(TAG, "player crashed", error);
            android.os.Process.killProcess(android.os.Process.myPid());
        });

        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_FULLSCREEN);

        root = new FrameLayout(this);
        root.setBackgroundColor(0xFF000000);
        surface = new SurfaceView(this);
        root.addView(surface, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT,
                Gravity.CENTER));
        status = new TextView(this);
        status.setTextColor(0xFFFFFFFF);
        status.setTextSize(22);
        status.setGravity(Gravity.CENTER);
        status.setPadding(40, 20, 40, 20);
        status.setBackgroundColor(0xAA000000);
        FrameLayout.LayoutParams sp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        sp.bottomMargin = 60;
        root.addView(status, sp);
        // اللمس: الضغطة الأولى تُظهر الشريط، والتالية توقف أو تكمل
        root.setOnClickListener(v -> {
            if (canSeek() && bar.getVisibility() != View.VISIBLE) showBar();
            else toggle();
        });
        setContentView(root);

        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        title = getIntent().getStringExtra(EXTRA_TITLE);
        if (title == null) title = "";
        nativeOnly = getIntent().getBooleanExtra(EXTRA_NATIVE_ONLY, false);
        maxHeight = getIntent().getIntExtra(EXTRA_MAX_HEIGHT, 480);
        if (nativeOnly && getIntent().getBooleanExtra(EXTRA_RESUME, false)) {
            if (title.equals(prefs.getString(RESUME_TITLE, null))) {
                positionMs = prefs.getLong(RESUME_MS, 0);
            }
        }
        // رابط محفوظ قد يكون منتهياً: عند فشل كل الروابط يطلب المشغّل استخراجاً جديداً (لا يشترط المتابعة)
        reextractIfFails = nativeOnly && getIntent().getBooleanExtra(EXTRA_CAN_REEXTRACT, false);
        parseExtraHeaders(getIntent().getStringExtra(EXTRA_HEADERS));
        loadUrls(getIntent().getStringExtra(EXTRA_URLS));
        if (nativeOnly) {
            buildBar();
            sp.bottomMargin = dp(90);
        }
        if (urls.isEmpty()) {
            fail("لا يوجد رابط لهذه القناة");
            return;
        }
        show(title + "\nجارٍ التحميل…"
                + (positionMs > 0 ? "\nمتابعة من " + clock(positionMs) : ""), false);
    }

    private void parseExtraHeaders(String headersJson) {
        defaultExtraHeaders.clear();
        if (headersJson == null || headersJson.trim().isEmpty()) return;
        try {
            JSONObject obj = new JSONObject(headersJson);
            Iterator<String> it = obj.keys();
            while (it.hasNext()) {
                String k = it.next();
                String v = obj.optString(k, "").trim();
                if (!k.trim().isEmpty() && !v.isEmpty()) {
                    defaultExtraHeaders.put(k.trim(), v);
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "bad extra headers json", e);
        }
    }

    private static String normalizeHeaderKey(String key) {
        if (key == null) return "";
        String lower = key.trim().toLowerCase(Locale.ROOT);
        if ("referer".equals(lower) || "referrer".equals(lower) || "http-referrer".equals(lower)) {
            return "Referer";
        }
        if ("user-agent".equals(lower) || "useragent".equals(lower) || "http-user-agent".equals(lower)) {
            return "User-Agent";
        }
        if ("origin".equals(lower) || "http-origin".equals(lower)) {
            return "Origin";
        }
        return key.trim();
    }

    private String extractRawUrl(String entry) {
        if (entry == null) return "";
        String trimmed = entry.trim();
        if (trimmed.startsWith("{")) {
            try {
                JSONObject obj = new JSONObject(trimmed);
                String u = obj.optString("url", "").trim();
                if (u.isEmpty()) u = obj.optString("direct_url", "").trim();
                if (u.isEmpty()) u = obj.optString("src", "").trim();
                Map<String, String> hMap = new HashMap<>(defaultExtraHeaders);
                JSONObject hObj = obj.optJSONObject("headers");
                if (hObj != null) {
                    Iterator<String> it = hObj.keys();
                    while (it.hasNext()) {
                        String k = it.next();
                        String v = hObj.optString(k, "").trim();
                        if (!v.isEmpty()) hMap.put(normalizeHeaderKey(k), v);
                    }
                }
                String ref = obj.optString("referer", obj.optString("Referer", "")).trim();
                if (!ref.isEmpty()) hMap.put("Referer", ref);
                String ua = obj.optString("user_agent",
                        obj.optString("userAgent", obj.optString("User-Agent", ""))).trim();
                if (!ua.isEmpty()) hMap.put("User-Agent", ua);
                if (!u.isEmpty() && !hMap.isEmpty()) {
                    urlHeadersMap.put(u, hMap);
                }
                return u;
            } catch (Exception ignored) {
            }
        }
        int at = trimmed.indexOf(HDR);
        String rawUrl = at < 0 ? trimmed : trimmed.substring(0, at).trim();
        Map<String, String> hMap = new HashMap<>(defaultExtraHeaders);
        if (at >= 0) {
            for (String pair : trimmed.substring(at + HDR.length()).split("&")) {
                int eq = pair.indexOf('=');
                if (eq < 0) continue;
                String key = pair.substring(0, eq).trim();
                String value = Uri.decode(pair.substring(eq + 1)).trim();
                if (value.isEmpty()) continue;
                if ("ua".equalsIgnoreCase(key) || "user-agent".equalsIgnoreCase(key)
                        || "useragent".equalsIgnoreCase(key)) {
                    hMap.put("User-Agent", value);
                } else if ("ref".equalsIgnoreCase(key) || "referer".equalsIgnoreCase(key)
                        || "referrer".equalsIgnoreCase(key)) {
                    hMap.put("Referer", value);
                } else {
                    hMap.put(normalizeHeaderKey(key), value);
                }
            }
        }
        if (!rawUrl.isEmpty() && !hMap.isEmpty()) {
            urlHeadersMap.put(rawUrl, hMap);
        }
        return rawUrl;
    }

    /** يرتّب الروابط: آخر رابط ناجح أولاً، والروابط التي سبّبت انهياراً في الآخر. */
    private void loadUrls(String json) {
        urlHeadersMap.clear();
        // علامة متبقية من تشغيل سابق تعني أن ذلك الرابط أسقط المشغّل
        crashed.addAll(prefs.getStringSet(CRASHED_KEY, new HashSet<String>()));
        String last = CrashMarker.take(marker());
        if (last != null) {
            crashed.add(last);
            prefs.edit().putStringSet(CRASHED_KEY, new HashSet<>(crashed)).commit();
        }
        List<String> bad = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(json);
            for (int i = 0; i < a.length(); i++) {
                String u = extractRawUrl(a.getString(i));
                if (u.isEmpty()) continue;
                if (crashed.contains(u)) bad.add(u); else urls.add(u);
            }
        } catch (Exception e) {
            Log.w(TAG, "bad url list", e);
        }
        String ok = prefs.getString("ok_" + title, null);
        if (ok != null && urls.remove(ok)) urls.add(0, ok);
        urls.addAll(bad);
    }

    private File marker() {
        return new File(getFilesDir(), CRASH_MARKER);
    }

    private void open(int i) {
        releasePlayer();
        index = i;
        asHls = false;
        String url = urls.get(i);
        show(title + "\nجارٍ التحميل…"
                + (urls.size() > 1 ? " (الرابط " + (i + 1) + " من " + urls.size() + ")" : ""), false);
        try {
            CrashMarker.write(marker(), url);
            player = build(url, crashed.contains(url));
            player.setVideoSurfaceView(surface);
            MediaItem item = MediaItem.fromUri(address(url));
            if (positionMs > 0) {
                player.setMediaItem(item, positionMs);
            } else {
                player.setMediaItem(item);
            }
            player.prepare();
            player.play();
            armStall();
        } catch (Throwable t) {
            Log.e(TAG, "open failed", t);
            lastError = t.getClass().getSimpleName();
            next();
        }
    }

    private static String address(String entry) {
        int at = entry.indexOf(HDR);
        return at < 0 ? entry : entry.substring(0, at);
    }

    private ExoPlayer build(String entry, boolean preferSoftware) {
        String cleanUrl = address(entry);
        String agent = USER_AGENT;
        Map<String, String> headers = new HashMap<>(defaultExtraHeaders);
        Map<String, String> specific = urlHeadersMap.get(cleanUrl);
        if (specific != null) {
            headers.putAll(specific);
        }
        if (headers.containsKey("User-Agent") && !headers.get("User-Agent").isEmpty()) {
            agent = headers.get("User-Agent");
        }
        Map<String, String> reqHeaders = new HashMap<>();
        for (Map.Entry<String, String> h : headers.entrySet()) {
            String normKey = normalizeHeaderKey(h.getKey());
            if (!"User-Agent".equals(normKey) && h.getValue() != null && !h.getValue().isEmpty()) {
                reqHeaders.put(normKey, h.getValue());
            }
        }
        // القنوات فقط: OkHttp مع Conscrypt ومفكّك FFmpeg. VOD والمسلسلات (nativeOnly) كما كانت.
        DataSource.Factory http;
        if (nativeOnly) {
            http = new DefaultHttpDataSource.Factory()
                    .setAllowCrossProtocolRedirects(true)
                    .setConnectTimeoutMs(15000)
                    .setReadTimeoutMs(15000)
                    .setUserAgent(agent)
                    .setDefaultRequestProperties(reqHeaders);
        } else {
            http = new OkHttpDataSource.Factory(NetUtil.client(lenient))
                    .setUserAgent(agent)
                    .setDefaultRequestProperties(reqHeaders);
        }
        DefaultRenderersFactory renderers = new DefaultRenderersFactory(this)
                .setEnableDecoderFallback(true);
        if (!nativeOnly) {
            // مفكّك FFmpeg احتياطي للصوت حين لا يدعم الجهاز الصيغة (AC3/EAC3/DTS...)
            renderers.setExtensionRendererMode(DefaultRenderersFactory.EXTENSION_RENDERER_MODE_ON);
        }
        if (preferSoftware) {
            renderers.setMediaCodecSelector((mime, secure, tunneling) -> {
                List<MediaCodecInfo> list = new ArrayList<>(
                        MediaCodecUtil.getDecoderInfos(mime, secure, tunneling));
                // البرمجي أولاً
                Collections.sort(list, (a, b) ->
                        Boolean.compare(a.hardwareAccelerated, b.hardwareAccelerated));
                return list;
            });
        }
        ExoPlayer p = new ExoPlayer.Builder(this, renderers)
                .setMediaSourceFactory(new DefaultMediaSourceFactory(http))
                .setLoadControl(loadControl())
                .build();
        p.setTrackSelectionParameters(p.getTrackSelectionParameters().buildUpon()
                .setMaxVideoSize((maxHeight * 16 + 8) / 9, maxHeight).build());
        p.addListener(new Player.Listener() {
            @Override public void onPlaybackStateChanged(int state) {
                if (p != player) return;
                if (state == Player.STATE_READY) {
                    ui.removeCallbacks(stall);
                    dead = false;
                    reextractIfFails = false;
                    prefs.edit().putString("ok_" + title, urls.get(index)).apply();
                    show(nativeOnly ? title : title + "\n▲ ▼ : مشغّل WebView", true);
                } else if (state == Player.STATE_BUFFERING) {
                    show(title + "\nجارٍ التحميل…", false);
                    armStall();
                } else if (state == Player.STATE_ENDED) {
                    if (nativeOnly && !p.isCurrentMediaItemLive()) {
                        videoEnded = true;
                        positionMs = 0;
                        String watchKey = getIntent().getStringExtra(EXTRA_WATCH_KEY);
                        if (watchKey != null && !watchKey.isEmpty()) {
                            Intent result = new Intent();
                            result.putExtra(EXTRA_WATCH_KEY, watchKey);
                            setResult(RESULT_WATCHED, result);
                        }
                        finish();   // انتهى الفيديو
                    } else {
                        next();   // البث المباشر لا ينتهي
                    }
                }
            }

            @Override public void onPlayerError(PlaybackException e) {
                if (p != player) return;
                Log.w(TAG, "playback error " + e.getErrorCodeName(), e);
                if (e.errorCode == PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW) {
                    p.seekToDefaultPosition();
                    p.prepare();
                    return;
                }
                // رابط HLS بلا امتداد .m3u8
                if (!asHls && e.errorCode
                        == PlaybackException.ERROR_CODE_PARSING_CONTAINER_UNSUPPORTED) {
                    asHls = true;
                    MediaItem hls = new MediaItem.Builder()
                            .setUri(Uri.parse(address(urls.get(index))))
                            .setMimeType(MimeTypes.APPLICATION_M3U8)
                            .build();
                    if (positionMs > 0) {
                        p.setMediaItem(hls, positionMs);
                    } else {
                        p.setMediaItem(hls);
                    }
                    p.prepare();
                    return;
                }
                lastError = e.getErrorCodeName();
                for (Throwable c = e.getCause(); c != null; c = c.getCause()) {
                    if (c instanceof HttpDataSource.InvalidResponseCodeException) {
                        lastError = "HTTP " + ((HttpDataSource.InvalidResponseCodeException) c).responseCode;
                    }
                    if (c instanceof SSLException) sslFailed = true;
                }
                if (sslFailed && !lenient) {
                    enableLenientSsl();
                    if (lenient) {
                        sslFailed = false;
                        final int again = index;
                        ui.post(() -> { if (!isFinishing() && !dead) open(again); });
                        return;
                    }
                }
                next();
            }
        });
        return p;
    }

    /**
     * البث المباشر كما كان. أما «تشغيل من رابط» (VOD وseries) فيُحمَّل مسبقاً حتى دقيقتين تقريباً
     * (ضمن 24 ميغابايت)، وبعد أي تعليق ينتظر 15 ثانية قبل الاستئناف، فيقلّ التقطيع المتكرر.
     */
    private DefaultLoadControl loadControl() {
        DefaultLoadControl.Builder b = new DefaultLoadControl.Builder();
        if (nativeOnly) {
            b.setBufferDurationsMs(30000, 120000, 3000, 15000)
                    .setTargetBufferBytes(24 * 1024 * 1024);
        } else {
            b.setBufferDurationsMs(20000, 40000, 2500, 5000)
                    .setTargetBufferBytes(16 * 1024 * 1024);
        }
        return b.setPrioritizeTimeOverSizeThresholds(false).build();
    }

    private void enableLenientSsl() {
        if (lenient) return;
        try {
            prevFactory = HttpsURLConnection.getDefaultSSLSocketFactory();
            prevVerifier = HttpsURLConnection.getDefaultHostnameVerifier();
            TrustManager[] tm = new TrustManager[]{new X509TrustManager() {
                @Override public void checkClientTrusted(X509Certificate[] c, String a) { }
                @Override public void checkServerTrusted(X509Certificate[] c, String a) { }
                @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            }};
            SSLContext ctx = SSLContext.getInstance("TLS");
            ctx.init(null, tm, new SecureRandom());
            HttpsURLConnection.setDefaultSSLSocketFactory(ctx.getSocketFactory());
            HttpsURLConnection.setDefaultHostnameVerifier((host, session) -> true);
            lenient = true;
        } catch (Throwable t) {
            Log.w(TAG, "lenient ssl failed", t);
        }
    }

    private void restoreSsl() {
        if (!lenient) return;
        try {
            if (prevFactory != null) HttpsURLConnection.setDefaultSSLSocketFactory(prevFactory);
            if (prevVerifier != null) HttpsURLConnection.setDefaultHostnameVerifier(prevVerifier);
        } catch (Throwable ignored) { }
        lenient = false;
    }

    @Override
    protected void onDestroy() {
        restoreSsl();
        super.onDestroy();
    }

    /** مهلة التعليق: لا تُحتسب أثناء الإيقاف المؤقت. */
    private void armStall() {
        ui.removeCallbacks(stall);
        if (player != null && player.getPlayWhenReady()
                && player.getPlaybackState() != Player.STATE_READY) {
            ui.postDelayed(stall, nativeOnly ? STALL_VIDEO_MS : STALL_MS);
        }
    }

    /** يطلب الانتقال للرابط التالي (خارج استدعاءات المشغّل، ومرة واحدة فقط). */
    private void next() {
        ui.removeCallbacks(stall);
        ui.removeCallbacks(advance);
        ui.post(advance);
    }

    /** ينتقل للرابط التالي، أو يعلن الفشل بعد تجربة الجميع. */
    private void advance() {
        if (isFinishing()) return;
        if (index + 1 < urls.size()) {
            open(index + 1);
        } else if (reextractIfFails) {
            setResult(RESULT_REEXTRACT);
            finish();
        } else if (nativeOnly) {
            fail("تعذّر التشغيل: " + lastError + "\nاضغط «موافق» لإعادة المحاولة");
        } else {
            useWeb(lastError + " | TLS: " + NetUtil.tls);   // فشلت كل الروابط: جرّب مشغّل WebView
        }
    }

    private void useWeb(String error) {
        setResult(RESULT_USE_WEB, new Intent().putExtra(EXTRA_ERROR, error));
        finish();
    }

    private void fail(String message) {
        dead = true;
        releasePlayer();
        show(title + "\n" + message, false);
    }

    private void show(String text, boolean autoHide) {
        ui.removeCallbacks(hideStatus);
        status.setText(text);
        status.setVisibility(View.VISIBLE);
        if (autoHide) ui.postDelayed(hideStatus, 3000);
    }

    private void toggle() {
        if (dead) {
            if (!urls.isEmpty()) {
                dead = false;
                sslFailed = false;
                lastError = "";
                open(0);
            }
        } else if (player != null) {
            if (player.getPlayWhenReady()) {
                ui.removeCallbacks(stall);
                player.pause();
                show(title + "\nمتوقف مؤقتاً ❚❚", false);
            } else {
                // البث الحي يعود إلى اللحظة الحالية، والفيديو يكمل من موضع التوقف
                if (!nativeOnly || player.isCurrentMediaItemLive()) player.seekToDefaultPosition();
                player.play();
                show(title, true);
                armStall();
            }
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private TextView barText() {
        TextView t = new TextView(this);
        t.setTextColor(0xFFFFFFFF);
        t.setTextSize(18);
        return t;
    }

    private void buildBar() {
        bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        // اليمين تقديم دائماً، حتى لو كانت لغة الجهاز عربية
        bar.setLayoutDirection(View.LAYOUT_DIRECTION_LTR);
        bar.setBackgroundColor(0xAA000000);
        bar.setPadding(dp(24), dp(14), dp(24), dp(14));
        bar.setClickable(true);
        barPosition = barText();
        barDuration = barText();
        seek = new SeekBar(this);
        seek.setMax(BAR_MAX);
        // الريموت يعالَج في dispatchKeyEvent، والشريط للمس والعرض
        seek.setFocusable(false);
        seek.setProgressTintList(ColorStateList.valueOf(0xFF4CAF50));
        seek.setThumbTintList(ColorStateList.valueOf(0xFF4CAF50));
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar b, int progress, boolean fromUser) {
                if (!fromUser || !canSeek()) return;
                scrubMs = clampPosition(player.getDuration() * progress / BAR_MAX);
                barPosition.setText(clock(scrubMs));
            }

            @Override public void onStartTrackingTouch(SeekBar b) {
                dragging = true;
                ui.removeCallbacks(commitScrub);
            }

            @Override public void onStopTrackingTouch(SeekBar b) {
                dragging = false;
                commitScrub();
                showBar();
            }
        });
        bar.addView(barPosition);
        bar.addView(seek, new LinearLayout.LayoutParams(0, dp(36), 1));
        bar.addView(barDuration);
        bar.setVisibility(View.GONE);
        root.addView(bar, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM));
    }

    private boolean canSeek() {
        return bar != null && !dead && player != null && !player.isCurrentMediaItemLive()
                && player.getPlaybackState() != Player.STATE_IDLE
                && player.getDuration() != C.TIME_UNSET && player.getDuration() > 0;
    }

    private long clampPosition(long ms) {
        return Math.max(0, Math.min(ms, player.getDuration() - 1000));
    }

    private void showBar() {
        if (!canSeek()) return;
        barShownAt = android.os.SystemClock.uptimeMillis();
        bar.setVisibility(View.VISIBLE);
        ui.removeCallbacks(barTick);
        barTick.run();
    }

    private void updateBar() {
        long duration = player.getDuration();
        long pos = scrubMs >= 0 ? scrubMs : player.getCurrentPosition();
        barPosition.setText(clock(pos));
        barDuration.setText(clock(duration));
        if (!dragging) seek.setProgress((int) (pos * BAR_MAX / duration));
    }

    private void commitScrub() {
        ui.removeCallbacks(commitScrub);
        long target = scrubMs;
        scrubMs = -1;
        if (target >= 0 && canSeek()) player.seekTo(target);
    }

    /** تقديم/ترجيع الفيديو (غير الحي) في «تشغيل من رابط»: VOD وseries. */
    private void seekBy(long deltaMs) {
        if (!nativeOnly || dead || player == null || player.isCurrentMediaItemLive()) return;
        if (player.getPlaybackState() == Player.STATE_IDLE) return;
        if (canSeek()) {
            scrubMs = clampPosition((scrubMs >= 0 ? scrubMs : player.getCurrentPosition()) + deltaMs);
            showBar();
            ui.removeCallbacks(commitScrub);
            ui.postDelayed(commitScrub, SCRUB_COMMIT_MS);
            return;
        }
        long duration = player.getDuration();
        long pos = player.getCurrentPosition() + deltaMs;
        if (pos < 0) pos = 0;
        if (duration != C.TIME_UNSET && pos > duration - 1000) pos = Math.max(0, duration - 1000);
        player.seekTo(pos);
        show(title + "\n" + clock(pos) + (duration != C.TIME_UNSET ? " / " + clock(duration) : ""), true);
    }

    private static String clock(long ms) {
        long s = Math.max(0, ms) / 1000;
        long h = s / 3600, m = (s % 3600) / 60, x = s % 60;
        return h > 0 ? String.format(Locale.US, "%d:%02d:%02d", h, m, x)
                : String.format(Locale.US, "%d:%02d", m, x);
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if (k == KeyEvent.KEYCODE_DPAD_CENTER || k == KeyEvent.KEYCODE_ENTER
                || k == KeyEvent.KEYCODE_NUMPAD_ENTER || k == KeyEvent.KEYCODE_SPACE
                || k == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE) {
            if (e.getAction() == KeyEvent.ACTION_DOWN && e.getRepeatCount() == 0) {
                // أثناء اختيار الدقيقة: «موافق» يقفز إليها فوراً
                if (scrubMs >= 0) {
                    commitScrub();
                } else {
                    toggle();
                    showBar();
                }
            }
            return true;
        }
        if (nativeOnly && (k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) showBar();
            return true;
        }
        if (nativeOnly && (k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_MEDIA_REWIND
                || k == KeyEvent.KEYCODE_DPAD_RIGHT || k == KeyEvent.KEYCODE_MEDIA_FAST_FORWARD)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) {
                long now = android.os.SystemClock.uptimeMillis();
                // الضغط المطوّل يكرّر التقديم كل ٤٠٠ مللي ثانية تقريباً
                if (e.getRepeatCount() == 0 || now - lastSeekAt >= SEEK_REPEAT_MS) {
                    lastSeekAt = now;
                    boolean back = k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_MEDIA_REWIND;
                    // كلما طال الضغط كبرت الخطوة: 10 ثوانٍ ثم 30 ثم دقيقة
                    long step = SEEK_STEP_MS * (e.getRepeatCount() > 60 ? 6 : e.getRepeatCount() > 20 ? 3 : 1);
                    seekBy(back ? -step : step);
                }
            }
            return true;
        }
        if (!nativeOnly && (k == KeyEvent.KEYCODE_DPAD_UP || k == KeyEvent.KEYCODE_DPAD_DOWN)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN && e.getRepeatCount() == 0) useWeb("");
            return true;
        }
        return super.dispatchKeyEvent(e);   // زر الرجوع يغلق المشغّل
    }

    @Override
    protected void onResume() {
        super.onResume();
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        if (player != null) {
            CrashMarker.write(marker(), urls.get(index));
        } else if (!dead && !urls.isEmpty()) {
            ui.removeCallbacks(start);
            ui.postDelayed(start, START_DELAY_MS);
        }
    }

    @Override
    protected void onPause() {
        // خروج طبيعي من الشاشة: احذف علامة الانهيار
        if (root != null) CrashMarker.clear(marker());
        savePosition();
        super.onPause();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (root != null) {
            ui.removeCallbacksAndMessages(null);
            releasePlayer();
            finish();   // لا تشغيل في الخلفية
        }
    }

    /** يقرأ موضع الفيديو الحالي. البث الحي، والمشغّل الذي لم يعرف موضعه بعد، لا يغيّران المحفوظ. */
    private void rememberPosition() {
        if (!nativeOnly || videoEnded || player == null || player.isCurrentMediaItemLive()) return;
        long now = player.getCurrentPosition();
        if (now > 0) positionMs = now;
    }

    /** يحفظ الموضع كي يتابَع الفيديو منه إن أُغلقت الشاشة (الأذان). */
    private void savePosition() {
        if (!nativeOnly || prefs == null) return;
        rememberPosition();
        if (positionMs > 0) {
            prefs.edit().putString(RESUME_TITLE, title).putLong(RESUME_MS, positionMs).commit();
        } else {
            prefs.edit().remove(RESUME_TITLE).remove(RESUME_MS).commit();
        }
    }

    private void releasePlayer() {
        ui.removeCallbacks(stall);
        ui.removeCallbacks(commitScrub);
        scrubMs = -1;
        if (bar != null) bar.setVisibility(View.GONE);
        rememberPosition();
        if (player != null) {
            ExoPlayer p = player;
            player = null;
            p.release();
        }
    }
}
