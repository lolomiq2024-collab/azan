package com.loai.azanhome;

import android.app.Activity;
import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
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
 * مستخرج روابط الفيديو عبر HTTP Worker فقط.
 * لا ينشئ WebView ولا ينفذ JavaScript داخل التطبيق؛ تبقى الواجهة الرئيسية مستقلة عنه.
 */
final class LinkExtractor {

    interface Callback {
        void onDone(List<String> entries, String status);
    }

    private static final String TAG = "AzanExtract";
    private static final String WORKER_EXTRACT_URL =
            // This branch is an isolated app test; the main cloudflare-preview app keeps its original worker.
            "https://azan-prestige-extractor-test.salati-little.workers.dev/extract-prestige-test";
    private static final String WORKER_USER_AGENT =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
    private static final long WORKER_CONNECT_TIMEOUT_S = 6;
    private static final long WORKER_READ_TIMEOUT_S = 45;
    private static final long WORKER_CALL_TIMEOUT_S = 45;
    private static final Pattern QUALITY = Pattern.compile(
            "(?<![0-9])(2160|1440|1080|720|576|480|360|240)(?![0-9])");

    // أبقينا توقيعات المنشئات متوافقة مع MainActivity والإصدارات السابقة.
    private final Context appContext;
    private final String pageUrl;
    private final Callback callback;
    private final int maxHeight;
    private final boolean bypassWorkerCache;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile Call workerCall;
    private volatile boolean finished;
    private volatile boolean cancelled;

    LinkExtractor(Activity activity, android.view.ViewGroup host, String pageUrl, Callback callback) {
        this(activity, host, pageUrl, 0, false, callback);
    }

    LinkExtractor(Activity activity, android.view.ViewGroup host, String pageUrl, int maxHeight, Callback callback) {
        this(activity, host, pageUrl, maxHeight, false, callback);
    }

    LinkExtractor(Activity activity, android.view.ViewGroup host, String pageUrl, int maxHeight,
            boolean bypassWorkerCache, Callback callback) {
        this.appContext = activity.getApplicationContext();
        this.pageUrl = pageUrl;
        this.maxHeight = maxHeight;
        this.bypassWorkerCache = bypassWorkerCache;
        this.callback = callback;
    }

    void start() {
        if (pageUrl == null || !(pageUrl.startsWith("http://") || pageUrl.startsWith("https://"))) {
            complete(new ArrayList<>(), "رابط الصفحة غير صالح؛ يجب أن يبدأ بـ http أو https");
            return;
        }

        // إذا أُدخل رابط بث مباشر بالفعل، لا حاجة إلى طلب Worker.
        if (isVideoUrl(pageUrl)) {
            Map<String, String> direct = new LinkedHashMap<>();
            direct.put(pageUrl, pageUrl);
            complete(buildEntries(direct), null);
            return;
        }

        // In the isolated Prestige test, watch1.php did not expose the stream,
        // while the matching play.php page did. Redirect only this exact test episode
        // to its known working player page; leave every other URL unchanged.
        final String extractionPageUrl = prestigeTestPlayerUrl(pageUrl);
        final String endpoint = WORKER_EXTRACT_URL
                + "?url=" + Uri.encode(extractionPageUrl)
                + (bypassWorkerCache ? "&refresh=1" : "");
        new Thread(() -> {
            Map<String, String> streams = new LinkedHashMap<>();
            String failure = null;
            try {
                OkHttpClient client = NetUtil.workerClient(appContext).newBuilder()
                        .connectTimeout(WORKER_CONNECT_TIMEOUT_S, TimeUnit.SECONDS)
                        .readTimeout(WORKER_READ_TIMEOUT_S, TimeUnit.SECONDS)
                        .callTimeout(WORKER_CALL_TIMEOUT_S, TimeUnit.SECONDS)
                        .build();
                Request request = new Request.Builder()
                        .url(endpoint)
                        .header("Accept", "application/json")
                        .header("User-Agent", WORKER_USER_AGENT)
                        .build();
                Call call = client.newCall(request);
                workerCall = call;
                if (cancelled || finished) {
                    call.cancel();
                    return;
                }
                try (Response response = call.execute()) {
                    ResponseBody body = response.body();
                    String raw = body == null ? "" : body.string();
                    if (!response.isSuccessful()) {
                        String detail = raw == null ? "" : raw.trim();
                        if (!detail.isEmpty()) {
                            try {
                                JSONObject errorJson = new JSONObject(detail);
                                String message = errorJson.optString("error",
                                        errorJson.optString("message", ""));
                                if (!message.isEmpty()) detail = message;
                            } catch (Exception ignored) {
                                // Keep the raw response when the server did not return JSON.
                            }
                            if (detail.length() > 300) detail = detail.substring(0, 300);
                        }
                        failure = "خادم الاستخراج أعاد HTTP " + response.code()
                                + (detail.isEmpty() ? "" : ": " + detail);
                    } else {
                        failure = parseWorkerResponse(raw, streams);
                    }
                }
            } catch (Throwable error) {
                if (!cancelled) {
                    Log.w(TAG, "HTTP worker failed", error);
                    failure = "تعذّر الاتصال بخادم الاستخراج: "
                            + (error.getMessage() == null ? "خطأ شبكة" : error.getMessage());
                }
            } finally {
                workerCall = null;
            }

            if (cancelled || finished) return;
            final String resultError = failure;
            final List<String> entries = streams.isEmpty()
                    ? new ArrayList<>() : buildEntries(streams);
            ui.post(() -> {
                if (cancelled || finished) return;
                if (!entries.isEmpty()) {
                    Log.i(TAG, "HTTP worker extracted " + entries.size() + " stream(s)");
                    complete(entries, null);
                } else {
                    complete(entries, resultError == null
                            ? "لم يعثر خادم الاستخراج على رابط بث مباشر" : resultError);
                }
            });
        }, "worker-extract").start();
    }

    private static String prestigeTestPlayerUrl(String sourceUrl) {
        final String[] approvedEpisodeIds = {
                "cfda6a479", "bcca94258", "3549e60d1", "1558b1dfa", "1774b69be",
                "4bbb11a8d", "e95d15abd", "e64dae252", "e127520aa", "78338e3ea",
                "2e96fe12d", "e8c6b0f8a", "2769c6ec6", "4f5a1fccc", "e9d559f0f"
        };
        try {
            Uri source = Uri.parse(sourceUrl);
            String vid = source.getQueryParameter("vid");
            boolean approved = false;
            for (String approvedId : approvedEpisodeIds) {
                if (approvedId.equals(vid)) {
                    approved = true;
                    break;
                }
            }
            if ("https".equalsIgnoreCase(source.getScheme())
                    && "brstejj.mom".equalsIgnoreCase(source.getHost())
                    && "/watch1.php".equals(source.getPath())
                    && approved
                    && source.getQueryParameterNames().size() == 1) {
                return source.buildUpon().path("/play.php").build().toString();
            }
        } catch (Exception ignored) {
            // Keep the original URL if it cannot be safely parsed.
        }
        return sourceUrl;
    }

    private String parseWorkerResponse(String raw, Map<String, String> out) throws Exception {
        if (raw == null || raw.trim().isEmpty()) return "استجابة خادم الاستخراج فارغة";
        JSONObject json = new JSONObject(raw);
        if (!json.optBoolean("ok", false)) {
            String error = json.optString("error", "لم يتم العثور على رابط بث مباشر");
            if (error.isEmpty()) return "لم يتم العثور على رابط بث مباشر";
            if ("No direct stream found via HTTP".equalsIgnoreCase(error.trim())) {
                return "لم يعثر المستخرج عبر HTTP على رابط بث مباشر. قد تتطلب الصفحة تنفيذ JavaScript أو تحققاً من الموقع.";
            }
            return error;
        }
        String defaultRef = json.optString("referer", pageUrl);
        JSONArray videos = json.optJSONArray("videos");
        if (videos != null) {
            for (int i = 0; i < videos.length(); i++) {
                JSONObject video = videos.optJSONObject(i);
                if (video == null) continue;
                addCandidate(video.optString("url", ""),
                        video.optString("referer", defaultRef), out);
            }
        }
        if (out.isEmpty()) {
            String direct = json.optString("direct_url", json.optString("url", ""));
            addCandidate(direct, defaultRef, out);
        }
        return out.isEmpty() ? "استجابة الخادم لا تحتوي على روابط بث صالحة" : null;
    }

    private void addCandidate(String url, String referer, Map<String, String> out) {
        if (url == null) return;
        String value = url.trim();
        if (!(value.startsWith("http://") || value.startsWith("https://"))) return;
        if (isLikelyAdUrl(value) || out.containsKey(value)) return;
        out.put(value, referer == null || referer.isEmpty() ? pageUrl : referer);
    }

    void cancel() {
        cancelled = true;
        Call call = workerCall;
        if (call != null) call.cancel();
    }

    private void complete(List<String> entries, String error) {
        if (finished || cancelled) return;
        finished = true;
        callback.onDone(entries, entries.isEmpty()
                ? (error == null ? "لا توجد روابط بث" : error) : null);
    }

    private List<String> buildEntries(Map<String, String> found) {
        List<String> urls = new ArrayList<>(found.keySet());
        java.util.Collections.sort(urls, (a, b) -> {
            int score = candidateScore(b) - candidateScore(a);
            return score != 0 ? score : adScore(a) - adScore(b);
        });
        List<String> sorted = new ArrayList<>();
        for (String url : urls) if (isMaster(url)) sorted.add(url);
        for (String url : urls) {
            if (!sorted.contains(url) && url.toLowerCase(Locale.ROOT).contains(".m3u8")) sorted.add(url);
        }
        for (String url : urls) if (!sorted.contains(url)) sorted.add(url);
        if (maxHeight > 0) sorted = byQuality(sorted);

        List<String> entries = new ArrayList<>();
        for (String url : sorted) {
            String referer = found.get(url);
            entries.add(url + "|hdr:ref=" + Uri.encode(referer == null ? pageUrl : referer)
                    + "&ua=" + Uri.encode(WORKER_USER_AGENT));
        }
        return entries;
    }

    private static boolean isVideoUrl(String url) {
        if (url == null) return false;
        String path = url;
        int query = path.indexOf('?');
        if (query >= 0) path = path.substring(0, query);
        path = path.toLowerCase(Locale.ROOT);
        return path.endsWith(".m3u8") || path.endsWith(".mp4")
                || path.endsWith(".mkv") || path.endsWith(".m3u");
    }

    private static boolean isLikelyAdUrl(String url) {
        if (url == null) return false;
        String value = url.toLowerCase(Locale.ROOT);
        String host = Uri.parse(url).getHost();
        host = host == null ? "" : host.toLowerCase(Locale.ROOT);
        if (host.contains("dailymotion.com") || host.contains("dmcdn.net")) return true;
        String[] markers = {"vast", "advert", "adserver", "ads/", "ads.",
                "promo", "trailer", "teaser", "preview", "preroll"};
        for (String marker : markers) if (value.contains(marker)) return true;
        return false;
    }

    private static int heightOf(String url) {
        String path = url;
        int query = path.indexOf('?');
        if (query > 0) path = path.substring(0, query);
        Matcher matcher = QUALITY.matcher(path.toLowerCase(Locale.ROOT));
        int height = 0;
        while (matcher.find()) height = Integer.parseInt(matcher.group(1));
        return height;
    }

    private List<String> byQuality(List<String> input) {
        List<String> master = new ArrayList<>();
        List<String> within = new ArrayList<>();
        List<String> unknown = new ArrayList<>();
        List<String> above = new ArrayList<>();
        for (String url : input) {
            int height = heightOf(url);
            if (isMaster(url)) master.add(url);
            else if (height == 0) unknown.add(url);
            else if (height <= maxHeight) within.add(url);
            else above.add(url);
        }
        java.util.Collections.sort(within, (a, b) -> heightOf(b) - heightOf(a));
        List<String> result = new ArrayList<>(master);
        result.addAll(within);
        result.addAll(unknown);
        result.addAll(above);
        return result;
    }

    private static boolean isMaster(String url) {
        return url.toLowerCase(Locale.ROOT).contains(".m3u8")
                && Pattern.compile("master|playlist", Pattern.CASE_INSENSITIVE).matcher(url).find();
    }

    private static int adScore(String url) {
        String value = url == null ? "" : url.toLowerCase(Locale.ROOT);
        int score = 0;
        String[] markers = {"vast", "advert", "adserver", "ads/", "ads.",
                "promo", "trailer", "teaser", "preview"};
        for (String marker : markers) if (value.contains(marker)) score += 10;
        return score;
    }

    private static int candidateScore(String url) {
        if (isLikelyAdUrl(url)) return -1000;
        String host = Uri.parse(url).getHost();
        host = host == null ? "" : host.toLowerCase(Locale.ROOT);
        if (host.equals("arabhd.onl") || host.endsWith(".arabhd.onl")) return 300;
        if (host.contains("trkarb") || host.endsWith("artrk.online")) return 250;
        return 0;
    }
}
