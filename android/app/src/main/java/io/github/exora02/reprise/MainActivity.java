package io.github.exora02.reprise;

import android.Manifest;
import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.window.OnBackInvokedDispatcher;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.HashSet;
import java.util.Set;

/** Reprise's own pages in a WebView. Links to anything else open outside: in the service's app when installed. */
public class MainActivity extends Activity {
    private static final String STARTING = "<html><body style='background:#0b0b0b;color:#6c6c6c;font:16px sans-serif;"
            + "display:flex;align-items:center;justify-content:center;height:90vh'>Starting Reprise...</body></html>";
    private WebView web;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        web.setBackgroundColor(0xff0b0b0b);
        setContentView(web);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {  // the page goes between the system bars and the keyboard
            web.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        web.addJavascriptInterface(new Bridge(), "RepriseApp");
        // A CSV report: the browser downloads it from Reprise, which keeps running meanwhile.
        web.setDownloadListener((url, agent, disposition, mime, length) -> openOutside(Uri.parse(url)));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (url.toString().startsWith(RepriseApp.HOME)) {
                    return false;
                }
                openOutside(url);
                if (view.getUrl() == null || !view.getUrl().startsWith(RepriseApp.HOME)) {
                    view.loadUrl(RepriseApp.HOME + "/flip");  // a shared link opened elsewhere: show the history here
                }
                return true;
            }
        });
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
            }
        }
        startForegroundService(new Intent(this, ServerService.class));
        if (state == null) {
            web.loadData(STARTING, "text/html", "utf-8");
            show(pathFor(getIntent(), "/"));
        } else {
            web.restoreState(state);
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String path = pathFor(intent, null);  // opening the app again keeps the page you were on
        if (path != null) {
            show(path);
        }
    }

    /** A link shared to Reprise or opened with it is converted; go=1 opens the result when only one service has it. */
    static String pathFor(Intent intent, String otherwise) {
        if (Intent.ACTION_SEND.equals(intent.getAction()) && intent.getStringExtra(Intent.EXTRA_TEXT) != null) {
            return "/flip?go=1&text=" + Uri.encode(intent.getStringExtra(Intent.EXTRA_TEXT));
        }
        if (Intent.ACTION_VIEW.equals(intent.getAction()) && intent.getDataString() != null) {
            return "/flip?go=1&url=" + Uri.encode(intent.getDataString());
        }
        return otherwise;
    }

    /** Loads a page once Reprise answers (it may still be starting). */
    private void show(String path) {
        new Thread(() -> {
            for (int i = 0; i < 300 && !ready(); i++) {
                try {
                    Thread.sleep(100);
                } catch (InterruptedException e) {
                    return;
                }
            }
            runOnUiThread(() -> web.loadUrl(RepriseApp.HOME + path));
        }).start();
    }

    private static boolean ready() {
        try {
            HttpURLConnection c = (HttpURLConnection) new URL(RepriseApp.HOME + "/health").openConnection();
            c.setConnectTimeout(500);
            c.setReadTimeout(1000);
            boolean ok = c.getResponseCode() == 200;
            c.disconnect();
            return ok;
        } catch (Exception e) {
            return false;
        }
    }

    /** In the app made for that link (TIDAL, Spotify...) when there is one, else in the browser. Never in Reprise
     * itself: it may be set to open music links, and would convert the result again. */
    private void openOutside(Uri url) {
        PackageManager pm = getPackageManager();
        Intent view = new Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Intent anyPage = new Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com")).addCategory(Intent.CATEGORY_BROWSABLE);
        Set<String> browsers = new HashSet<>();
        for (ResolveInfo r : pm.queryIntentActivities(anyPage, PackageManager.MATCH_ALL)) {
            browsers.add(r.activityInfo.packageName);
        }
        String target = null;
        for (ResolveInfo r : pm.queryIntentActivities(view, PackageManager.MATCH_ALL)) {
            String p = r.activityInfo.packageName;
            if (!p.equals(getPackageName()) && !browsers.contains(p)) {
                target = p;
                break;
            }
        }
        if (target == null) {
            ResolveInfo browser = pm.resolveActivity(anyPage, PackageManager.MATCH_DEFAULT_ONLY);
            if (browser != null && browsers.contains(browser.activityInfo.packageName)) {
                target = browser.activityInfo.packageName;
            } else if (!browsers.isEmpty()) {
                target = browsers.iterator().next();
            }
        }
        if (target != null) {
            view.setPackage(target);
        }
        try {
            startActivity(view);
        } catch (Exception e) {  // nothing can open it
            web.evaluateJavascript("alert('No app can open this link.')", null);
        }
    }

    private void back() {
        if (web.canGoBack()) {
            web.goBack();
        } else {
            moveTaskToBack(true);  // Reprise keeps running; Quit is in its notification
        }
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {  // Android 12 and older
        back();
    }

    /** What the pages can ask the app for (window.RepriseApp). Only Reprise's own pages load here. */
    private class Bridge {
        @JavascriptInterface
        public void share(String text) {
            Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text);
            startActivity(Intent.createChooser(send, null));
        }

        @JavascriptInterface
        public String paste() {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            ClipData clip = cm.getPrimaryClip();
            return clip != null && clip.getItemCount() > 0 ? String.valueOf(clip.getItemAt(0).coerceToText(MainActivity.this)) : "";
        }

        @JavascriptInterface
        public void openLinkSettings() {
            Intent settings = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
                    ? new Intent(Settings.ACTION_APP_OPEN_BY_DEFAULT_SETTINGS, Uri.parse("package:" + getPackageName()))
                    : new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()));
            startActivity(settings);
        }
    }
}
