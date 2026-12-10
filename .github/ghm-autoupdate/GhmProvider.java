package com.ghm.autoupdate;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.pm.PackageManager;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.graphics.drawable.Icon;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * GitHub Manager Auto Update (kit version 7).
 * Added to the app automatically at build time. It
 *  - checks the latest GitHub Release of this repository every time the app is opened (and again every 30 minutes),
 *  - keeps retrying with growing pauses, and as soon as the network comes back, if a check failed,
 *  - remembers a found update, so it is shown even when the phone is offline at the next start,
 *  - shows What's new, downloads the APK inside the app and opens the Android installer,
 *  - adds a "Check for updates" screen (app settings link in Android App info, and a long-press launcher shortcut).
 * It is a ContentProvider, so it starts by itself and also serves the downloaded APK to the installer.
 */
public class GhmProvider extends ContentProvider {
    private static final String REPO = "__GHM_REPO__";
    private static final String PREFS = "ghm_autoupdate";
    private static final String APK_NAME = "update.apk";
    private static final long RECHECK_MS = 30L * 60L * 1000L;

    /** Result of a check. */
    public static class Info {
        public long code;
        public String name = "";
        public String notes = "";
        public String url = "";
        public long size;
        public String sha256 = "";
    }

    public interface Callback {
        /** info is null when there is no release; error is null when the check worked. */
        void done(Info info, String error);
    }

    private static class HttpError extends IOException {
        final int code;
        HttpError(int code) { super("HTTP " + code); this.code = code; }
    }

    private static final Handler UI = new Handler(Looper.getMainLooper());
    private static Application app;
    private static Activity current;
    private static boolean working = false;
    private static boolean cancelDownload = false;
    private static boolean storedChecked = false;
    private static int failCount = 0;
    private static long nextTry = 0;
    private static long shownCode = -1;

    private static File readyApk;
    private static boolean installWanted = false;
    private static AlertDialog shown;
    private static Activity shownOwner;

    @Override
    public boolean onCreate() {
        Context c = getContext();
        if (c != null) hook(c, 0);
        return true;
    }

    private static void hook(final Context c, final int tries) {
        Context a = c.getApplicationContext();
        if (a instanceof Application) {
            register((Application) a);
        } else if (tries < 40) {
            UI.postDelayed(new Runnable() {
                @Override public void run() { hook(c, tries + 1); }
            }, 250);
        }
    }

    // ------------------------------------------------------------ public helpers

    /** Opens the "Check for updates" screen. Call this from your own settings screen if you like. */
    public static void openUpdateScreen(Context c) {
        Intent i = new Intent(c, GhmSettingsActivity.class);
        if (!(c instanceof Activity)) i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        c.startActivity(i);
    }

    public static long installedCode() {
        try {
            PackageInfo pi = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            return pi.versionCode;
        } catch (Exception e) {
            return 0;
        }
    }

    public static String installedName() {
        try {
            PackageInfo pi = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            return pi.versionName == null ? "" : pi.versionName;
        } catch (Exception e) {
            return "";
        }
    }

    /** Checks now (own thread) and reports on the UI thread. */
    public static void checkNow(final Callback cb) {
        new Thread(new Runnable() {
            @Override public void run() {
                Info r = null;
                String err = null;
                try {
                    r = fetch();
                } catch (Exception e) {
                    err = e.getMessage() == null ? "unknown error" : e.getMessage();
                }
                final Info ri = r;
                final String re = err;
                UI.post(new Runnable() {
                    @Override public void run() { cb.done(ri, re); }
                });
            }
        }).start();
    }

    // ------------------------------------------------------------ start up

    private static void register(Application a) {
        if (app != null) return;
        app = a;
        a.registerActivityLifecycleCallbacks(new Application.ActivityLifecycleCallbacks() {
            @Override public void onActivityCreated(Activity activity, Bundle b) { }
            @Override public void onActivityStarted(Activity activity) { }
            @Override public void onActivityResumed(Activity activity) {
                current = activity;
                if (readyApk != null && installWanted) {
                    tryInstall(activity);
                    return;
                }
                if (activity instanceof GhmSettingsActivity) return;
                showStoredOffer();
                if (!working && System.currentTimeMillis() >= nextTry) startCheck();
            }
            @Override public void onActivityPaused(Activity activity) {
                if (current == activity) current = null;
            }
            @Override public void onActivityStopped(Activity activity) { }
            @Override public void onActivitySaveInstanceState(Activity activity, Bundle b) { }
            @Override public void onActivityDestroyed(Activity activity) {
                if (shown != null && shownOwner == activity) {
                    try { shown.dismiss(); } catch (Exception ignored) { }
                    shown = null;
                    shownOwner = null;
                }
            }
        });
        watchNetwork(a);
        addShortcut(a);
        scheduleBackgroundCheck(a);
    }

    /** When the phone gets a connection and the last check failed, check again right away. */
    private static void watchNetwork(Application a) {
        try {
            ConnectivityManager cm = (ConnectivityManager) a.getSystemService(Context.CONNECTIVITY_SERVICE);
            NetworkRequest rq = new NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build();
            cm.registerNetworkCallback(rq, new ConnectivityManager.NetworkCallback() {
                @Override public void onAvailable(Network network) {
                    UI.post(new Runnable() {
                        @Override public void run() {
                            if (failCount > 0 && !working && current != null) startCheck();
                        }
                    });
                }
            });
        } catch (Throwable ignored) {
        }
    }

    /** Long-press the app icon on the home screen: "Check for updates". */
    private static void addShortcut(Application a) {
        if (Build.VERSION.SDK_INT < 25) return;
        try {
            ShortcutManager sm = (ShortcutManager) a.getSystemService(Context.SHORTCUT_SERVICE);
            Intent i = new Intent(a, GhmSettingsActivity.class);
            i.setAction(Intent.ACTION_VIEW);
            ShortcutInfo si = new ShortcutInfo.Builder(a, "ghm_check_update")
                .setShortLabel("Check for updates")
                .setLongLabel("Check for updates")
                .setIcon(Icon.createWithResource(a, a.getApplicationInfo().icon))
                .setIntent(i)
                .build();
            sm.addDynamicShortcuts(Collections.singletonList(si));
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------ check

    private static SharedPreferences prefs() {
        return app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static void startCheck() {
        if (app == null) return;
        working = true;
        new Thread(new Runnable() {
            @Override public void run() {
                Info r = null;
                boolean ok = true;
                try {
                    r = fetch();
                } catch (Exception e) {
                    ok = false;
                }
                final Info ri = r;
                final boolean fine = ok;
                UI.post(new Runnable() {
                    @Override public void run() { finished(ri, fine); }
                });
            }
        }).start();
    }

    private static void finished(Info info, boolean ok) {
        working = false;
        long now = System.currentTimeMillis();
        if (!ok) {
            failCount++;
            long wait = Math.min(15000L << Math.min(failCount - 1, 6), 10L * 60L * 1000L);
            nextTry = now + wait;
            UI.postDelayed(new Runnable() {
                @Override public void run() {
                    if (!working && current != null && System.currentTimeMillis() >= nextTry) startCheck();
                }
            }, wait + 500);
            return;
        }
        failCount = 0;
        nextTry = now + RECHECK_MS;
        if (info == null || info.code <= installedCode()) {
            prefs().edit().remove("offer").apply();
            return;
        }
        storeOffer(info);
        if (shownCode != info.code) showOffer(info);
    }

    private static void storeOffer(Info i) {
        try {
            JSONObject o = new JSONObject();
            o.put("code", i.code).put("name", i.name).put("notes", i.notes).put("url", i.url).put("size", i.size).put("sha", i.sha256);
            prefs().edit().putString("offer", o.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    /** An update found earlier is shown again at the next start even without internet. */
    private static void showStoredOffer() {
        if (storedChecked) return;
        storedChecked = true;
        try {
            String s = prefs().getString("offer", null);
            if (s == null) return;
            JSONObject o = new JSONObject(s);
            Info i = new Info();
            i.code = o.getLong("code");
            i.name = o.optString("name");
            i.notes = o.optString("notes");
            i.url = o.optString("url");
            i.size = o.optLong("size");
            i.sha256 = o.optString("sha");
            if (i.code > installedCode() && shownCode != i.code) {
                showOffer(i);
            } else if (i.code <= installedCode()) {
                prefs().edit().remove("offer").apply();
            }
        } catch (Exception ignored) {
        }
    }

    public static boolean betaEnabled() {
        try { return prefs().getBoolean("beta", false); } catch (Exception e) { return false; }
    }

    public static void setBeta(boolean on) {
        try { prefs().edit().putBoolean("beta", on).apply(); } catch (Exception ignored) { }
    }

    /** Reads the newest release: stable, and also beta when the user switched beta on. Null when nothing is published. */
    private static Info fetch() throws Exception {
        if (app == null || REPO.length() < 3) return null;
        Info stable = fetchFrom("https://github.com/" + REPO + "/releases/latest/download/", true);
        if (!betaEnabled()) return stable;
        Info beta = null;
        try {
            beta = fetchFrom("https://github.com/" + REPO + "/releases/download/beta/", false);
        } catch (Exception ignored) {
        }
        if (beta != null && (stable == null || beta.code > stable.code)) return beta;
        return stable;
    }

    private static Info fetchFrom(String base, boolean apiFallback) throws Exception {
        try {
            String j = httpGet(base + "update.json");
            JSONObject o = new JSONObject(j);
            Info i = new Info();
            i.code = o.getLong("versionCode");
            i.name = o.optString("versionName", String.valueOf(i.code));
            i.notes = o.optString("whatsNew", "").trim();
            i.size = o.optLong("size", 0);
            i.sha256 = o.optString("sha256", "");
            String apk = o.getString("apk");
            i.url = base + URLEncoder.encode(apk, "UTF-8").replace("+", "%20");
            return i;
        } catch (HttpError e) {
            if (e.code != 404) throw e;
        } catch (org.json.JSONException ignored) {
        }
        if (!apiFallback) return null;
        // older releases without update.json: use the GitHub API
        String json;
        try {
            json = httpGet("https://api.github.com/repos/" + REPO + "/releases/latest");
        } catch (HttpError e) {
            if (e.code == 404) return null;
            throw e;
        }
        JSONObject o = new JSONObject(json);
        if (o.optBoolean("draft") || o.optBoolean("prerelease")) return null;
        String body = o.optString("body", "");
        Matcher m = Pattern.compile("versionCode:\\s*(\\d+)").matcher(body);
        if (!m.find()) return null;
        JSONArray assets = o.optJSONArray("assets");
        if (assets == null) return null;
        Info i = new Info();
        i.code = Long.parseLong(m.group(1));
        for (int k = 0; k < assets.length(); k++) {
            JSONObject a = assets.getJSONObject(k);
            if (a.optString("name", "").toLowerCase().endsWith(".apk")) {
                i.url = a.optString("browser_download_url", "");
                i.size = a.optLong("size", 0);
                break;
            }
        }
        if (i.url.length() == 0) return null;
        int cut = body.indexOf("\n---");
        i.notes = (cut >= 0 ? body.substring(0, cut) : body).trim();
        i.name = o.optString("name", o.optString("tag_name", String.valueOf(i.code)));
        return i;
    }

    private static String httpGet(String u) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(u).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(20000);
        c.setRequestProperty("Accept", "application/vnd.github+json");
        c.setRequestProperty("User-Agent", "GhmAutoUpdate");
        int code = c.getResponseCode();
        if (code != 200) throw new HttpError(code);
        InputStream in = c.getInputStream();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        in.close();
        return out.toString("UTF-8");
    }

    // ------------------------------------------------------------ dialogs

    private static void showOffer(final Info info) {
        final Activity act = current;
        if (act == null || act.isFinishing()) return;
        if (shown != null && shown.isShowing()) return;
        shownCode = info.code;
        final int pad = (int) (20 * act.getResources().getDisplayMetrics().density);
        final int maxH = act.getResources().getDisplayMetrics().heightPixels * 45 / 100;
        LinearLayout box = new LinearLayout(act);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad / 2, pad, 0);
        TextView head = new TextView(act);
        head.setText("Version " + info.name + " is available. You are using " + installedName() + ".");
        head.setTextSize(16);
        box.addView(head);
        if (info.notes.length() > 0) {
            TextView label = new TextView(act);
            label.setText("What's new:");
            label.setPadding(0, pad / 2, 0, pad / 4);
            label.setTextSize(16);
            box.addView(label);
            // long text scrolls inside its own area
            ScrollView sv = new ScrollView(act) {
                @Override protected void onMeasure(int w, int h) {
                    super.onMeasure(w, View.MeasureSpec.makeMeasureSpec(maxH, View.MeasureSpec.AT_MOST));
                }
            };
            TextView body = new TextView(act);
            body.setText(info.notes);
            body.setTextSize(15);
            body.setTextIsSelectable(true);
            sv.addView(body);
            box.addView(sv, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        }
        shownOwner = act;
        shown = new AlertDialog.Builder(act)
            .setTitle("Update available")
            .setView(box)
            .setPositiveButton("Update", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) { startDownload(act, info); }
            })
            .setNegativeButton("Later", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) { askNotifyOnce(act); }
            })
            .show();
    }

    /** After "Later": ask once for the notification permission so a background check can remind the user. */
    private static void askNotifyOnce(Activity a) {
        try {
            if (Build.VERSION.SDK_INT >= 33 && !prefs().getBoolean("asked_notify", false)
                && a.checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                prefs().edit().putBoolean("asked_notify", true).apply();
                a.requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 4712);
            }
        } catch (Throwable ignored) {
        }
    }

    /** Downloads the APK with a progress dialog, then opens the installer. */
    public static void startDownload(final Activity act, final Info info) {
        if (working) return;
        File old = new File(new File(app.getCacheDir(), "ghm_update"), APK_NAME);
        if (old.exists() && info.size > 0 && old.length() == info.size && prefs().getLong("downloaded_code", -1) == info.code) {
            readyApk = old;
            showDownloaded(act);
            return;
        }
        working = true;
        cancelDownload = false;
        LinearLayout box = new LinearLayout(act);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(48, 32, 48, 16);
        final TextView text = new TextView(act);
        text.setText("Downloading update...");
        final ProgressBar bar = new ProgressBar(act, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        box.addView(text);
        box.addView(bar);
        final AlertDialog dlg = new AlertDialog.Builder(act)
            .setTitle("Updating")
            .setView(box)
            .setCancelable(false)
            .setNegativeButton("Cancel", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) { cancelDownload = true; }
            })
            .create();
        dlg.show();
        shown = dlg;
        shownOwner = act;
        final String url = info.url;
        final long expected = info.size;
        new Thread(new Runnable() {
            @Override public void run() {
                File dir = new File(app.getCacheDir(), "ghm_update");
                dir.mkdirs();
                final File out = new File(dir, APK_NAME);
                String error = null;
                try {
                    if (out.exists()) out.delete();
                    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                    c.setConnectTimeout(20000);
                    c.setReadTimeout(30000);
                    c.setRequestProperty("User-Agent", "GhmAutoUpdate");
                    int code = c.getResponseCode();
                    if (code != 200) throw new IOException("HTTP " + code);
                    final long total = c.getContentLength() > 0 ? c.getContentLength() : expected;
                    InputStream in = c.getInputStream();
                    FileOutputStream fos = new FileOutputStream(out);
                    byte[] buf = new byte[32 * 1024];
                    long done = 0;
                    long lastPost = 0;
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        if (cancelDownload) throw new IOException("cancelled");
                        fos.write(buf, 0, n);
                        done += n;
                        long now = System.currentTimeMillis();
                        if (total > 0 && now - lastPost > 300) {
                            lastPost = now;
                            final int pct = (int) (done * 100 / total);
                            final long dn = done;
                            UI.post(new Runnable() {
                                @Override public void run() {
                                    bar.setProgress(pct);
                                    text.setText("Downloading update... " + pct + "% (" + (dn / 1024 / 1024) + " MB of " + (total / 1024 / 1024) + " MB)");
                                }
                            });
                        }
                    }
                    fos.flush();
                    fos.close();
                    in.close();
                    if (expected > 0 && out.length() != expected) throw new IOException("incomplete download");
                    if (info.sha256.length() == 64 && !info.sha256.equalsIgnoreCase(sha256Of(out))) {
                        throw new IOException("the downloaded file is damaged (checksum does not match)");
                    }
                } catch (Exception e) {
                    error = e.getMessage() == null ? "download failed" : e.getMessage();
                    out.delete();
                }
                final String err = error;
                UI.post(new Runnable() {
                    @Override public void run() {
                        working = false;
                        try { dlg.dismiss(); } catch (Exception ignored) { }
                        shown = null;
                        shownOwner = null;
                        if (err != null) {
                            if (!"cancelled".equals(err) && app != null) {
                                Toast.makeText(app, "Update failed: " + err + ". Please try again.", Toast.LENGTH_LONG).show();
                            }
                            return;
                        }
                        readyApk = out;
                        prefs().edit().putLong("downloaded_code", info.code).apply();
                        showDownloaded(current != null ? current : act);
                    }
                });
            }
        }).start();
    }

    /** 100% downloaded: tell the user, then Close or Install. */
    private static void showDownloaded(final Activity act) {
        if (act == null || act.isFinishing() || readyApk == null) return;
        if (shown != null && shown.isShowing()) {
            try { shown.dismiss(); } catch (Exception ignored) { }
        }
        shownOwner = act;
        shown = new AlertDialog.Builder(act)
            .setTitle("Update downloaded")
            .setMessage("The update was downloaded successfully. Tap Install to install it over the current version, or Close to install it later.")
            .setCancelable(false)
            .setNegativeButton("Close", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) { installWanted = false; }
            })
            .setPositiveButton("Install", new DialogInterface.OnClickListener() {
                @Override public void onClick(DialogInterface d, int w) {
                    installWanted = true;
                    tryInstall(act);
                }
            })
            .show();
    }

    /** Opens the Android installer. Asks for "Allow from this source" first when that permission is missing. */
    private static void tryInstall(final Activity act) {
        if (readyApk == null || !installWanted || act == null || act.isFinishing()) return;
        if (shown != null && shown.isShowing()) return;
        if (Build.VERSION.SDK_INT >= 26 && !act.getPackageManager().canRequestPackageInstalls()) {
            shownOwner = act;
            shown = new AlertDialog.Builder(act)
                .setTitle("Allow installing updates")
                .setMessage("Android needs your permission to install the update. Tap Open settings, switch on Allow from this source, then come back: the installer opens by itself.")
                .setPositiveButton("Open settings", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) {
                        Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + act.getPackageName()));
                        act.startActivity(i);
                    }
                })
                .setNegativeButton("Cancel", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) { installWanted = false; }
                })
                .setCancelable(false)
                .show();
            return;
        }
        installWanted = false;
        try {
            Uri uri = Uri.parse("content://" + act.getPackageName() + ".ghm.autoupdate/" + APK_NAME);
            Intent i = new Intent(Intent.ACTION_VIEW);
            i.setDataAndType(uri, "application/vnd.android.package-archive");
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(i);
        } catch (Exception e) {
            Toast.makeText(act, "Could not open the installer: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private static String sha256Of(File f) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        FileInputStream in = new FileInputStream(f);
        try {
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
        } finally {
            in.close();
        }
        StringBuilder sb = new StringBuilder();
        for (byte x : md.digest()) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    // ------------------------------------------------------------ background check (every 12 hours)

    /** Used by the background job: the newer release, or null. Never shows a dialog. */
    static Info checkSilently() {
        try {
            Info i = fetch();
            if (i != null && i.code > installedCode()) {
                storeOffer(i);
                return i;
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    static void notifyUpdate(Context c, Info i) {
        try {
            if (Build.VERSION.SDK_INT >= 33
                && c.checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) return;
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (Build.VERSION.SDK_INT >= 26) {
                nm.createNotificationChannel(new NotificationChannel("ghm_update", "App updates", NotificationManager.IMPORTANCE_DEFAULT));
            }
            Intent open = new Intent(c, GhmSettingsActivity.class);
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            int flags = Build.VERSION.SDK_INT >= 23 ? (PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT) : PendingIntent.FLAG_UPDATE_CURRENT;
            PendingIntent pi = PendingIntent.getActivity(c, 0, open, flags);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(c, "ghm_update") : new Notification.Builder(c);
            b.setSmallIcon(c.getApplicationInfo().icon)
                .setContentTitle("Update available")
                .setContentText("Version " + i.name + " is ready. Tap to update.")
                .setContentIntent(pi)
                .setAutoCancel(true);
            nm.notify(4712, b.build());
        } catch (Throwable ignored) {
        }
    }

    private static void scheduleBackgroundCheck(Application a) {
        if (Build.VERSION.SDK_INT < 24) return;
        try {
            JobScheduler js = (JobScheduler) a.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js.getPendingJob(4711) != null) return;
            JobInfo job = new JobInfo.Builder(4711, new ComponentName(a, GhmJobService.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(12L * 60L * 60L * 1000L)
                .build();
            js.schedule(job);
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------ serves the APK to the installer

    private File apkFile() {
        return new File(new File(getContext().getCacheDir(), "ghm_update"), APK_NAME);
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File f = apkFile();
        if (!f.exists()) throw new FileNotFoundException("no update file");
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) {
        MatrixCursor c = new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        c.addRow(new Object[]{APK_NAME, apkFile().length()});
        return c;
    }

    @Override public String getType(Uri uri) { return "application/vnd.android.package-archive"; }
    @Override public Uri insert(Uri uri, ContentValues values) { return null; }
    @Override public int delete(Uri uri, String selection, String[] args) { return 0; }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) { return 0; }
}
