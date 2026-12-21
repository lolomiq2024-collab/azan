package com.loai.azanhome;

import android.content.Context;
import android.content.Intent;
import android.net.Uri;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** فتح قناة بث مباشر في MX Player أو VLC. */
final class ExternalPlayer {

    private static final String HDR = "|hdr:";
    private static final String[] MX = {"com.mxtech.videoplayer.pro", "com.mxtech.videoplayer.ad"};
    private static final String[] VLC = {"org.videolan.vlc"};

    private ExternalPlayer() { }

    static String name(String player) {
        return "vlc".equals(player) ? "VLC" : "MX Player";
    }

    /** نية التشغيل، أو null إن لم يكن المشغّل مثبتاً. */
    static Intent intent(Context context, String player, String title, String entry,
            String headersJson) {
        String pkg = null;
        for (String candidate : "vlc".equals(player) ? VLC : MX) {
            if (context.getPackageManager().getLaunchIntentForPackage(candidate) != null) {
                pkg = candidate;
                break;
            }
        }
        if (pkg == null) return null;

        int at = entry.indexOf(HDR);
        String url = at < 0 ? entry : entry.substring(0, at).trim();
        Intent i = new Intent(Intent.ACTION_VIEW);
        i.setDataAndType(Uri.parse(url), "video/*");
        i.setPackage(pkg);
        i.putExtra("title", title);
        // MX يقبل الترويسات كمصفوفة (اسم، قيمة، ...). أما VLC فلا يقبلها عبر النية.
        if (!"vlc".equals(player)) {
            List<String> pairs = new ArrayList<>();
            for (Map.Entry<String, String> h : headers(entry, headersJson).entrySet()) {
                pairs.add(h.getKey());
                pairs.add(h.getValue());
            }
            if (!pairs.isEmpty()) i.putExtra("headers", pairs.toArray(new String[0]));
        }
        return i;
    }

    /** ترويسات القناة: العامة (JSON) ثم ما بعد ‎|hdr: في الرابط. */
    private static Map<String, String> headers(String entry, String headersJson) {
        Map<String, String> map = new LinkedHashMap<>();
        try {
            JSONObject o = new JSONObject(headersJson);
            for (Iterator<String> it = o.keys(); it.hasNext(); ) {
                String key = it.next();
                put(map, key, o.optString(key, ""));
            }
        } catch (Exception ignored) {
        }
        int at = entry.indexOf(HDR);
        if (at >= 0) {
            for (String pair : entry.substring(at + HDR.length()).split("&")) {
                int eq = pair.indexOf('=');
                if (eq > 0) put(map, pair.substring(0, eq), Uri.decode(pair.substring(eq + 1)));
            }
        }
        return map;
    }

    private static void put(Map<String, String> map, String key, String value) {
        String k = key.trim();
        String v = value.trim();
        if (k.isEmpty() || v.isEmpty()) return;
        String lower = k.toLowerCase(Locale.ROOT);
        if (lower.equals("ua") || lower.equals("useragent") || lower.equals("user-agent")
                || lower.equals("http-user-agent")) {
            k = "User-Agent";
        } else if (lower.equals("ref") || lower.equals("referer") || lower.equals("referrer")
                || lower.equals("http-referrer")) {
            k = "Referer";
        } else if (lower.equals("origin") || lower.equals("http-origin")) {
            k = "Origin";
        }
        map.put(k, v);
    }
}
