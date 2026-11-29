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
import android.app.role.RoleManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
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
import android.widget.Toast;

import java.io.File;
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
    private MoviesPage movies;      // أفلام ومسلسلات (يوتيوب)، فوق الصفحة
    private boolean adhanActive = false;
    private static final int REQ_PLAYER = 10;
    private static final int REQ_HOME_ROLE = 11;
    private boolean playerOpen = false;
    private long roleAskedAt = 0;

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

        /** «تشغيل من رابط»: يطلب رابط صفحة، يستخرج منها رابط الفيديو ويشغّله. */
        @JavascriptInterface
        public void openExtractor() {
            runOnUiThread(() -> showExtractMenu());
        }

        /** بداية الأذان: يتوقف الفيديو وتظهر شاشة الأذان. */
        @JavascriptInterface
        public void adhanStarted() {
            runOnUiThread(() -> {
                adhanActive = true;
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
            runOnUiThread(() -> openPlayer(title, urlsJson));
        }

        /** يغلق المشغّل (مثلاً عند الأذان). */
        @JavascriptInterface
        public void stopVideo() {
            runOnUiThread(() -> { if (playerOpen) finishActivity(REQ_PLAYER); });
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
        });

        web.loadUrl(START_URL);
        web.requestFocus();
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

    // ---------- تشغيل من رابط (مستخرج الروابط) ----------

    private LinkExtractor extractor;
    private AlertDialog extractDialog;

    /** القائمة تُقرأ من GitHub عند كل فتح (فلا حاجة لإعادة البناء)، وإلا من آخر نسخة محفوظة، وإلا من النسخة المرفقة. */
    private static final String[] EXTRACT_LIST_URLS = {
            "https://raw.githubusercontent.com/lolomiq2024-collab/azan/main/channels/extract_list.json",
            "https://raw.githubusercontent.com/lolomiq2024-collab/azan/extractor-player/channels/extract_list.json"
    };
    private boolean extractLoading = false;

    private void showExtractMenu() {
        if (extractor != null || playerOpen || adhanActive || extractLoading) return;
        extractLoading = true;
        toast("جارٍ تحميل القائمة…");
        new Thread(() -> {
            final String json = loadExtractList();
            runOnUiThread(() -> {
                extractLoading = false;
                if (web != null) showExtractMenu(json);
            });
        }).start();
    }

    private String loadExtractList() {
        SharedPreferences sp = getSharedPreferences("extract", MODE_PRIVATE);
        for (String url : EXTRACT_LIST_URLS) {
            try {
                String txt = new HomeBridge().httpGet(url);
                if (txt != null) {
                    new JSONArray(txt);   // يتأكد أنها قائمة صالحة
                    sp.edit().putString("list", txt).apply();
                    return txt;
                }
            } catch (Throwable ignored) {
            }
        }
        String cached = sp.getString("list", null);
        if (cached != null) return cached;
        try (java.io.InputStream in = getAssets().open("extract_list.json")) {
            java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toString("UTF-8");
        } catch (Exception e) {
            return "[]";
        }
    }

    /** يعرض القائمة: [{"title":"..","url":"https://.."}] */
    private void showExtractMenu(String json) {
        if (extractor != null || playerOpen || adhanActive) return;
        final List<String> titles = new java.util.ArrayList<>();
        final List<String> urls = new java.util.ArrayList<>();
        try {
            JSONArray arr = new JSONArray(json);
            for (int i = 0; i < arr.length(); i++) {
                org.json.JSONObject o = arr.getJSONObject(i);
                String t = o.optString("title", "").trim();
                String u = o.optString("url", "").trim();
                if (!t.isEmpty() && u.startsWith("http")) {
                    titles.add(t);
                    urls.add(u);
                }
            }
        } catch (Exception ignored) {
        }
        if (titles.isEmpty()) {
            askExtractUrl();
            return;
        }
        String[] items = new String[titles.size() + 1];
        items[0] = "✏  إدخال رابط يدوي";
        for (int i = 0; i < titles.size(); i++) items[i + 1] = titles.get(i);
        new AlertDialog.Builder(this)
                .setTitle("تشغيل من رابط")
                .setItems(items, (dlg, which) -> {
                    if (which == 0) askExtractUrl();
                    else startExtract(urls.get(which - 1), titles.get(which - 1));
                })
                .setNegativeButton("إغلاق", null)
                .show();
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

    private void startExtract(final String pageUrl, final String title) {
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
        extractor = new LinkExtractor(this, root, pageUrl, (entries, status) -> {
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
            openPlayer(title != null ? title : (host == null ? "فيديو" : host),
                    new JSONArray(entries).toString(), true);
        });
        extractor.start();
    }

    private void showMovies() {
        if (movies != null || adhanActive || web == null) return;
        movies = new MoviesPage(this, () -> {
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

    private void openPlayer(String title, String urlsJson) {
        openPlayer(title, urlsJson, false);
    }

    private void openPlayer(String title, String urlsJson, boolean nativeOnly) {
        if (playerOpen) return;
        Intent i = new Intent(this, PlayerActivity.class);
        i.putExtra(PlayerActivity.EXTRA_TITLE, title);
        i.putExtra(PlayerActivity.EXTRA_URLS, urlsJson);
        i.putExtra(PlayerActivity.EXTRA_NATIVE_ONLY, nativeOnly);
        try {
            startActivityForResult(i, REQ_PLAYER);
            playerOpen = true;
        } catch (Exception e) {
            toast("تعذّر فتح المشغّل");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_PLAYER) {
            if (resultCode == PlayerActivity.RESULT_USE_WEB) {
                String error = data == null ? null : data.getStringExtra(PlayerActivity.EXTRA_ERROR);
                if (error != null && !error.isEmpty()) {
                    toast("المشغّل المدمج: " + error + "\nجارٍ تجربة WebView");
                }
                js("if(window.nativeVideoFallback){nativeVideoFallback();}");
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
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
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
                toast("توقف المشغّل المدمج، جارٍ تجربة WebView");
                js("if(window.nativeVideoCrashed){nativeVideoCrashed();}");
            }
        }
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
