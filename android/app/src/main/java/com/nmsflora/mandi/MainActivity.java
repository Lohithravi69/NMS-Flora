package com.nmsflora.mandi;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.app.TimePickerDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.print.PrintAttributes;
import android.print.PrintDocumentAdapter;
import android.print.PrintManager;
import android.view.KeyEvent;
import android.view.Menu;
import android.view.MenuItem;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.appcompat.app.AppCompatActivity;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;

public class MainActivity extends AppCompatActivity {

    private static final String PREFS_NAME = "NMSFloraPrefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String KEY_LAST_VERSION_CODE = "last_seen_version_code";
    private static final String KEY_LAST_VERSION_NAME = "last_seen_version_name";
    private static final String DEFAULT_URL = "http://192.168.1.100:8080";
    private static final int REQ_POST_NOTIFICATIONS = 5101;

    private WebView webView;
    private SwipeRefreshLayout swipeRefresh;
    private SharedPreferences prefs;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);

        swipeRefresh = new SwipeRefreshLayout(this);
        webView = new WebView(this);
        swipeRefresh.addView(webView);
        setContentView(swipeRefresh);

        // Configure WebView Settings for High Performance Mandi Billing
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(false);

        // JavaScript Print Interface
        webView.addJavascriptInterface(new WebAppInterface(this), "AndroidNative");

        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                swipeRefresh.setRefreshing(false);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                swipeRefresh.setRefreshing(false);
                if (request.isForMainFrame()) {
                    showConnectionErrorDialog();
                }
            }
        });

        // Pull to refresh
        swipeRefresh.setOnRefreshListener(() -> webView.reload());

        // File download handling for CSV cycle exports and PDFs
        webView.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) -> {
            try {
                DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
                request.setMimeType(mimetype);
                String cookies = CookieManager.getInstance().getCookie(url);
                request.addRequestHeader("cookie", cookies);
                request.addRequestHeader("User-Agent", userAgent);
                request.setDescription("Downloading NMS Flora Mandi File...");
                request.setTitle(URLUtil.guessFileName(url, contentDisposition, mimetype));
                request.allowScanningByMediaScanner();
                request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, URLUtil.guessFileName(url, contentDisposition, mimetype));
                DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                if (dm != null) {
                    dm.enqueue(request);
                    Toast.makeText(getApplicationContext(), "Downloading File...", Toast.LENGTH_SHORT).show();
                }
            } catch (Exception e) {
                Toast.makeText(getApplicationContext(), "Download Failed: " + e.getMessage(), Toast.LENGTH_LONG).show();
            }
        });

        // Setup daily reminder notification channel & exact alarm
        DailyReminderReceiver.ensureChannel(this);
        requestNotificationPermissionIfNeeded();
        int remHour = prefs.getInt(DailyReminderReceiver.KEY_REMINDER_HOUR, 10);
        int remMin = prefs.getInt(DailyReminderReceiver.KEY_REMINDER_MINUTE, 0);
        DailyReminderReceiver.scheduleDailyExactAlarm(this, remHour, remMin);

        // Load configured server (or deep-link from daily reminder notification)
        loadMandiServer(getIntent());
        showChangelogIfVersionBumped();
    }

    private void showChangelogIfVersionBumped() {
        int currentCode = BuildConfig.VERSION_CODE;
        String currentName = BuildConfig.VERSION_NAME;
        int lastCode = prefs.getInt(KEY_LAST_VERSION_CODE, -1);
        String lastName = prefs.getString(KEY_LAST_VERSION_NAME, "");
        if (currentCode != lastCode || !currentName.equals(lastName)) {
            showChangelogDialog(currentName);
            prefs.edit()
                    .putInt(KEY_LAST_VERSION_CODE, currentCode)
                    .putString(KEY_LAST_VERSION_NAME, currentName)
                    .apply();
        }
    }

    private void showChangelogDialog(String versionName) {
        StringBuilder body = new StringBuilder();
        try (InputStream is = getAssets().open("changelog.json");
             BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
            StringBuilder raw = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) {
                raw.append(line);
            }
            JSONArray arr = new JSONArray(raw.toString());
            JSONObject matched = null;
            for (int i = 0; i < arr.length(); i++) {
                JSONObject item = arr.getJSONObject(i);
                if (versionName.equals(item.optString("version"))) {
                    matched = item;
                    break;
                }
            }
            if (matched == null && arr.length() > 0) {
                matched = arr.getJSONObject(0);
            }
            if (matched != null) {
                String title = matched.optString("title", "Release Notes");
                body.append(title).append("\n\n");
                JSONArray changes = matched.optJSONArray("changes");
                if (changes != null) {
                    for (int i = 0; i < changes.length(); i++) {
                        body.append("• ").append(changes.getString(i)).append("\n");
                    }
                }
            }
        } catch (Exception e) {
            body.append("Updated to version ").append(versionName);
        }

        new AlertDialog.Builder(this)
                .setTitle("What's New in NMS Flora v" + versionName)
                .setMessage(body.toString().trim())
                .setPositiveButton("Got It", (d, w) -> d.dismiss())
                .show();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        loadMandiServer(intent);
    }

    private void requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED) {
                ActivityCompat.requestPermissions(
                        this,
                        new String[]{Manifest.permission.POST_NOTIFICATIONS},
                        REQ_POST_NOTIFICATIONS
                );
            }
        }
    }

    private void loadMandiServer() {
        loadMandiServer(getIntent());
    }

    private void loadMandiServer(Intent intent) {
        String serverUrl = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);
        if (!serverUrl.startsWith("http://") && !serverUrl.startsWith("https://")) {
            serverUrl = "http://" + serverUrl;
        }
        String targetHash = intent != null ? intent.getStringExtra(DailyReminderReceiver.EXTRA_TARGET_HASH) : null;
        if (targetHash != null && !targetHash.isEmpty()) {
            serverUrl = serverUrl.replaceAll("/+$", "") + "/" + targetHash;
        }
        swipeRefresh.setRefreshing(true);
        webView.loadUrl(serverUrl);
    }

    private void showServerConfigDialog() {
        AlertDialog.Builder builder = new AlertDialog.Builder(this);
        builder.setTitle(getString(R.string.change_server));
        builder.setMessage(getString(R.string.enter_server_url));

        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad / 2, pad, 0);

        final EditText input = new EditText(this);
        input.setText(prefs.getString(KEY_SERVER_URL, DEFAULT_URL));
        input.setSelection(input.getText().length());
        layout.addView(input);

        final TextView latencyStatus = new TextView(this);
        latencyStatus.setPadding(0, pad / 2, 0, pad / 4);
        latencyStatus.setText("Tap 'Test Connection' to ping /api/ping");
        layout.addView(latencyStatus);

        final Button testBtn = new Button(this);
        testBtn.setText("Test Connection (/api/ping)");
        testBtn.setOnClickListener(v -> {
            String raw = input.getText().toString().trim();
            if (!raw.startsWith("http://") && !raw.startsWith("https://")) {
                raw = "http://" + raw;
            }
            final String targetUrl = raw.replaceAll("/+$", "") + "/api/ping";
            latencyStatus.setText("Testing " + targetUrl + " ...");
            Executors.newSingleThreadExecutor().execute(() -> {
                long t0 = System.nanoTime();
                try {
                    HttpURLConnection conn = (HttpURLConnection) new URL(targetUrl).openConnection();
                    conn.setConnectTimeout(5000);
                    conn.setReadTimeout(5000);
                    conn.setRequestMethod("GET");
                    int code = conn.getResponseCode();
                    long latencyMs = (System.nanoTime() - t0) / 1_000_000L;
                    conn.disconnect();
                    runOnUiThread(() -> {
                        if (code >= 200 && code < 300) {
                            latencyStatus.setText("Connected! Latency: " + latencyMs + " ms (HTTP " + code + ")");
                        } else {
                            latencyStatus.setText("Server returned HTTP " + code + " (" + latencyMs + " ms)");
                        }
                    });
                } catch (Exception ex) {
                    long latencyMs = (System.nanoTime() - t0) / 1_000_000L;
                    runOnUiThread(() -> latencyStatus.setText("Connection failed (" + latencyMs + " ms): " + ex.getMessage()));
                }
            });
        });
        layout.addView(testBtn);

        builder.setView(layout);

        builder.setPositiveButton(getString(R.string.save), (dialog, which) -> {
            String newUrl = input.getText().toString().trim();
            if (!newUrl.isEmpty()) {
                prefs.edit().putString(KEY_SERVER_URL, newUrl).apply();
                loadMandiServer();
            }
        });
        builder.setNegativeButton(getString(R.string.cancel), (dialog, which) -> dialog.cancel());
        builder.show();
    }

    private void showConnectionErrorDialog() {
        new AlertDialog.Builder(this)
                .setTitle("Cannot Connect to Mandi Server")
                .setMessage("Could not connect to: " + prefs.getString(KEY_SERVER_URL, DEFAULT_URL) +
                        "\n\nPlease verify:\n1. Server PC is powered on with NMS Flora running.\n2. This Android phone/tablet is connected to the same Mandi Wi-Fi network.")
                .setPositiveButton("Change Server IP", (dialog, which) -> showServerConfigDialog())
                .setNegativeButton("Retry", (dialog, which) -> webView.reload())
                .show();
    }

    // Native Print bridge for Brother & Epson Mandi Printers
    public class WebAppInterface {
        Context mContext;

        WebAppInterface(Context c) {
            mContext = c;
        }

        @JavascriptInterface
        public void printPage() {
            runOnUiThread(() -> {
                PrintManager printManager = (PrintManager) getSystemService(Context.PRINT_SERVICE);
                if (printManager != null) {
                    PrintDocumentAdapter printAdapter = webView.createPrintDocumentAdapter("NMS_Flora_Bill");
                    printManager.print("NMS Flora Print Job", printAdapter, new PrintAttributes.Builder().build());
                }
            });
        }
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, "👑 Owner Console");
        menu.add(0, 2, 1, "⚡ Billing Counter Mode");
        menu.add(0, 3, 2, "⚙️ Change Mandi Server IP");
        menu.add(0, 4, 3, "⏰ Daily Reminder Time");
        menu.add(0, 5, 4, "📋 What's New (v" + BuildConfig.VERSION_NAME + ")");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        String base = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);
        if (!base.startsWith("http://") && !base.startsWith("https://")) {
            base = "http://" + base;
        }
        if (item.getItemId() == 1) {
            webView.loadUrl(base + "/#owner");
            return true;
        } else if (item.getItemId() == 2) {
            webView.loadUrl(base + "/#tab-daily");
            return true;
        } else if (item.getItemId() == 3) {
            showServerConfigDialog();
            return true;
        } else if (item.getItemId() == 4) {
            int curH = prefs.getInt(DailyReminderReceiver.KEY_REMINDER_HOUR, 10);
            int curM = prefs.getInt(DailyReminderReceiver.KEY_REMINDER_MINUTE, 0);
            new TimePickerDialog(this, (view, hourOfDay, minute) -> {
                prefs.edit()
                        .putInt(DailyReminderReceiver.KEY_REMINDER_HOUR, hourOfDay)
                        .putInt(DailyReminderReceiver.KEY_REMINDER_MINUTE, minute)
                        .apply();
                DailyReminderReceiver.scheduleDailyExactAlarm(this, hourOfDay, minute);
                Toast.makeText(this, String.format("Daily reminder set for %02d:%02d", hourOfDay, minute), Toast.LENGTH_SHORT).show();
            }, curH, curM, true).show();
            return true;
        } else if (item.getItemId() == 5) {
            showChangelogDialog(BuildConfig.VERSION_NAME);
            return true;
        }
        return super.onOptionsItemSelected(item);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if ((keyCode == KeyEvent.KEYCODE_BACK) && webView.canGoBack()) {
            webView.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }
}
