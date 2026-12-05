package com.raviudeshi.oscarstv;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

/**
 * The whole app is the TV page at oscars.raviudeshi.com/tv/ in a full-screen WebView, so it updates with the
 * site every day. This class passes remote buttons to the page and opens movies in the streaming apps.
 */
public class MainActivity extends Activity {
    static final String SITE = "https://oscars.raviudeshi.com/tv/";
    private WebView web;
    private boolean pageReady = false;
    private String pendingFilm = null;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(11, 10, 13));
        web.setFocusable(true);
        web.setFocusableInTouchMode(true);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);   // the films (tv.json) are always fetched fresh; Refresh clears the rest
        web.addJavascriptInterface(new Bridge(), "OscarsTV");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (u.getHost() != null && u.getHost().endsWith("raviudeshi.com")) return false;
                openLink(null, u.toString(), u.toString());   // any other link goes to an app
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    v.loadData("<body style='background:#0b0a0d;color:#f4f1ea;font:28px sans-serif;display:grid;place-items:center;height:90vh;margin:0'>"
                            + "<div style='text-align:center'>Can't reach Watch Good Movies.<br><small style='color:#a59fae'>Check the internet connection, then press OK to try again.</small></div>"
                            + "<script>document.onkeydown=e=>{if(e.key==='Enter')location.href='" + SITE + "'}</script></body>", "text/html", "utf-8");
                }
            }
        });
        setContentView(web);
        hideBars();
        pendingFilm = filmFrom(getIntent());
        web.loadUrl(SITE);
        web.requestFocus();

        ChannelSync.schedule(this);
        new Thread(() -> ChannelSync.sync(getApplicationContext(), this)).start();
    }

    /** New home screen rows ask to be shown one at a time: Android TV shows one question at a time. */
    private static final java.util.ArrayDeque<Long> asking = new java.util.ArrayDeque<>();

    static void askToShow(Activity a, java.util.List<Long> ids) {
        boolean idle = asking.isEmpty();
        asking.addAll(ids);
        if (idle) askNext(a);
    }

    private static void askNext(Activity a) {
        Long id = asking.peek();
        if (id == null) return;
        try {
            a.startActivityForResult(new Intent(android.media.tv.TvContract.ACTION_REQUEST_CHANNEL_BROWSABLE)
                    .putExtra(android.media.tv.TvContract.EXTRA_CHANNEL_ID, (long) id), 7);
        } catch (Exception e) {
            asking.clear();
        }
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == 7) { asking.poll(); askNext(this); }
    }

    private void hideBars() {
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    static String filmFrom(Intent i) {
        if (i == null) return null;
        if (i.getStringExtra("film") != null) return i.getStringExtra("film");
        Uri d = i.getData();
        if (d != null && "oscarswatch".equals(d.getScheme())) {
            String p = d.getPath();
            return p == null ? null : Uri.decode(p.replaceFirst("^/", ""));
        }
        return null;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String f = filmFrom(intent);
        if (f != null) {
            if (pageReady) openFilm(f); else pendingFilm = f;
        }
    }

    private void openFilm(String id) {
        web.evaluateJavascript("window.tvOpenFilm && tvOpenFilm(" + org.json.JSONObject.quote(id) + ")", null);
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideBars();
        web.onResume();
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    /** Remote buttons go straight to the page, so focus never gets lost in the WebView. */
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        String k = null;
        switch (e.getKeyCode()) {
            case KeyEvent.KEYCODE_DPAD_UP: k = "Up"; break;
            case KeyEvent.KEYCODE_DPAD_DOWN: k = "Down"; break;
            case KeyEvent.KEYCODE_DPAD_LEFT: k = "Left"; break;
            case KeyEvent.KEYCODE_DPAD_RIGHT: k = "Right"; break;
            case KeyEvent.KEYCODE_DPAD_CENTER:
            case KeyEvent.KEYCODE_ENTER:
            case KeyEvent.KEYCODE_NUMPAD_ENTER:
            case KeyEvent.KEYCODE_BUTTON_A: k = "Select"; break;
            case KeyEvent.KEYCODE_BACK:
            case KeyEvent.KEYCODE_BUTTON_B:
                if (e.getAction() == KeyEvent.ACTION_UP) goBack();
                return true;
        }
        if (k != null && pageReady) {
            if (e.getAction() == KeyEvent.ACTION_DOWN && !(k.equals("Select") && e.getRepeatCount() > 0)) {
                web.evaluateJavascript("window.tvKey && tvKey('" + k + "')", null);
            }
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    private void goBack() {
        if (!pageReady) { finish(); return; }
        web.evaluateJavascript("window.tvBack ? tvBack() : false", r -> { if (!"true".equals(r)) finish(); });
    }

    /** Opens a movie in its streaming app: JustWatch's Android TV link, then the app itself, then the web page. */
    boolean openLink(String svc, String tv, String webUrl) {
        PackageManager pm = getPackageManager();
        String pkg = Services.installed(pm, svc);
        if (tv != null && !tv.isEmpty()) {
            try {
                Intent i = tv.startsWith("intent:") ? Intent.parseUri(tv, Intent.URI_INTENT_SCHEME) : new Intent(Intent.ACTION_VIEW, Uri.parse(tv));
                i.setSelector(null);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                if (i.getPackage() == null && i.getComponent() == null && pkg != null) {
                    Intent withPkg = new Intent(i).setPackage(pkg);
                    try { startActivity(withPkg); return true; } catch (ActivityNotFoundException ignored) { }
                }
                startActivity(i);
                return true;
            } catch (Exception ignored) { }
        }
        if (pkg != null) {   // the app is there but didn't take the link: open it at home
            Intent i = pm.getLeanbackLaunchIntentForPackage(pkg);
            if (i == null) i = pm.getLaunchIntentForPackage(pkg);
            if (i != null) {
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                try {
                    startActivity(i);
                    runOnUiThread(() -> Toast.makeText(this, "Opened " + svc + ". Search for the movie there.", Toast.LENGTH_LONG).show());
                    return true;
                } catch (Exception ignored) { }
            }
        }
        if (webUrl != null && !webUrl.isEmpty()) {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(webUrl)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                return true;
            } catch (Exception ignored) { }
        }
        return false;
    }

    class Bridge {
        @JavascriptInterface
        public boolean open(String svc, String tv, String webUrl) { return openLink(svc, tv, webUrl); }

        @JavascriptInterface
        public void ready() {
            runOnUiThread(() -> {
                pageReady = true;
                if (pendingFilm != null) { openFilm(pendingFilm); pendingFilm = null; }
            });
        }

        /** The page's service switches, so the home screen rows show the same services. */
        @JavascriptInterface
        public void setServices(String json) {
            SharedPreferences p = getSharedPreferences("tv", MODE_PRIVATE);
            if (json.equals(p.getString("services", ""))) return;
            p.edit().putString("services", json).apply();
            new Thread(() -> ChannelSync.sync(getApplicationContext(), null)).start();
        }

        @JavascriptInterface
        public boolean isApp() { return true; }

        /** The Refresh button: drop the cached page and load the newest one from the site. */
        @JavascriptInterface
        public void reload() {
            runOnUiThread(() -> {
                pageReady = false;
                web.clearCache(true);
                web.loadUrl(SITE + "?r=" + System.currentTimeMillis());
            });
        }
    }
}
