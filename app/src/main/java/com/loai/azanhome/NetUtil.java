package com.loai.azanhome;

import android.util.Log;

import java.security.GeneralSecurityException;
import java.security.Provider;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

import org.conscrypt.Conscrypt;

import okhttp3.ConnectionSpec;
import okhttp3.OkHttpClient;

/**
 * عميل OkHttp مشترك لمشغّل القنوات، بطبقة TLS من Conscrypt (بدل القديمة في أندرويد 5).
 * الوضع المتساهل (lenient) يتجاوز فحص الشهادات، ويُستخدم فقط بعد فشل SSL كما كان سابقاً.
 */
final class NetUtil {

    private static final String TAG = "AzanNet";
    private static OkHttpClient strict;
    private static OkHttpClient lenient;
    /** طبقة TLS المستخدمة فعلاً، تظهر في رسالة فشل القناة. */
    static volatile String tls = "-";

    private NetUtil() { }

    static synchronized OkHttpClient client(boolean lenientSsl) {
        if (lenientSsl) {
            if (lenient == null) lenient = build(true);
            return lenient;
        }
        if (strict == null) strict = build(false);
        return strict;
    }

    private static OkHttpClient build(boolean trustAll) {
        OkHttpClient.Builder b = new OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(20, TimeUnit.SECONDS)
                .followRedirects(true)
                .followSslRedirects(true)
                .connectionSpecs(Arrays.asList(
                        ConnectionSpec.MODERN_TLS,
                        ConnectionSpec.COMPATIBLE_TLS,
                        ConnectionSpec.CLEARTEXT));
        try {
            useTls(b, trustAll, Conscrypt.newProvider());
            tls = "Conscrypt";
            Log.i(TAG, "TLS: Conscrypt");
        } catch (Throwable t) {
            // تعذّر تحميل Conscrypt: نرجع إلى طبقة TLS الخاصة بالنظام
            tls = "النظام (" + t.getClass().getSimpleName() + ")";
            Log.w(TAG, "TLS: system (Conscrypt failed)", t);
            if (trustAll) {
                try {
                    useTls(b, true, null);
                } catch (Throwable ignored) {
                    // يبقى العميل الصارم إن تعذّر الإعداد
                }
            }
        }
        return b.build();
    }

    private static void useTls(OkHttpClient.Builder b, boolean trustAll, Provider provider)
            throws GeneralSecurityException {
        final X509TrustManager tm = trustAll ? new X509TrustManager() {
            @Override public void checkClientTrusted(X509Certificate[] c, String a) { }
            @Override public void checkServerTrusted(X509Certificate[] c, String a) { }
            @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        } : Tls.manager(null);
        SSLContext ctx = provider == null
                ? SSLContext.getInstance("TLS") : SSLContext.getInstance("TLS", provider);
        ctx.init(null, new TrustManager[]{tm}, new SecureRandom());
        b.sslSocketFactory(ctx.getSocketFactory(), tm);
        if (trustAll) b.hostnameVerifier((host, session) -> true);
    }
}
