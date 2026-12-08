package ghm;

import java.awt.GraphicsEnvironment;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.Charset;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.swing.JOptionPane;
import javax.swing.SwingUtilities;

/**
 * GitHub Manager Auto Update for Java and Kotlin (JVM) programs (kit version 3). JDK only, no libraries.
 * Added to your project automatically when the release is built, together with ghm_version.txt and one call
 * GhmUpdate.auto() at the start of main().
 *   - checks the latest GitHub Release in the background, retries after network errors,
 *   - remembers a found update (also shown when the next start is offline),
 *   - shows What's new and downloads the new jar next to the running one.
 * From a terminal:  java -cp yourprogram.jar ghm.GhmUpdate check   |   update
 */
public final class GhmUpdate {
    private static final String REPO = "__GHM_REPO__";
    private static final Charset UTF8 = Charset.forName("UTF-8");

    public static final class Info {
        public String version = "";
        public String notes = "";
        public String asset = "";
        public long size;
    }

    private GhmUpdate() { }

    public static String currentVersion() {
        InputStream in = GhmUpdate.class.getResourceAsStream("/ghm_version.txt");
        if (in == null) return "0";
        try {
            return new String(readAll(in), UTF8).trim();
        } catch (IOException e) {
            return "0";
        } finally {
            try { in.close(); } catch (IOException ignored) { }
        }
    }

    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        return out.toByteArray();
    }

    private static String escape(String s) {
        return s.replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n");
    }

    private static String unescape(String s) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' && i + 1 < s.length()) {
                char d = s.charAt(++i);
                b.append(d == 'n' ? '\n' : d);
            } else {
                b.append(c);
            }
        }
        return b.toString();
    }

    private static Info parse(String text) {
        Map<String, String> m = new HashMap<String, String>();
        for (String line : text.split("\r?\n")) {
            int i = line.indexOf('=');
            if (i > 0) m.put(line.substring(0, i).trim(), line.substring(i + 1));
        }
        String v = m.get("versionName");
        if (v == null) return null;
        Info info = new Info();
        info.version = v.trim();
        info.asset = m.get("asset") != null ? m.get("asset") : (m.get("apk") != null ? m.get("apk") : "");
        info.notes = m.get("whatsNew") != null ? unescape(m.get("whatsNew")).trim() : "";
        try { info.size = Long.parseLong(m.get("size").trim()); } catch (Exception ignored) { }
        return info;
    }

    private static String serialize(Info i) {
        return "versionName=" + i.version + "\nasset=" + i.asset + "\nsize=" + i.size + "\nwhatsNew=" + escape(i.notes) + "\n";
    }

    private static int[] nums(String v) {
        Matcher m = Pattern.compile("\\d+").matcher(v);
        int[] r = new int[16];
        int k = 0;
        while (m.find() && k < r.length) {
            try { r[k++] = Integer.parseInt(m.group()); } catch (NumberFormatException e) { r[k++] = 0; }
        }
        return r;
    }

    public static boolean newer(Info info) {
        if (info == null) return false;
        int[] a = nums(info.version);
        int[] b = nums(currentVersion());
        for (int i = 0; i < a.length; i++) {
            if (a[i] != b[i]) return a[i] > b[i];
        }
        return false;
    }

    private static HttpURLConnection open(String u, int readMs) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(u).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(readMs);
        c.setRequestProperty("User-Agent", "GhmAutoUpdate");
        return c;
    }

    /** Latest release or null when there is none yet. Throws on network errors. */
    public static Info fetch() throws IOException {
        HttpURLConnection c = open("https://github.com/" + REPO + "/releases/latest/download/update.txt", 20000);
        int code = c.getResponseCode();
        if (code == 404) return null;
        if (code != 200) throw new IOException("HTTP " + code);
        InputStream in = c.getInputStream();
        try {
            return parse(new String(readAll(in), UTF8));
        } finally {
            in.close();
        }
    }

    /** Returns the release when it is newer than the running version, otherwise null. */
    public static Info check() throws IOException {
        Info i = fetch();
        return newer(i) ? i : null;
    }

    public static File appDir() {
        try {
            File f = new File(GhmUpdate.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            return f.isFile() ? f.getParentFile() : new File(".");
        } catch (Exception e) {
            return new File(".");
        }
    }

    /** Downloads the new file into dir and returns it. */
    public static File download(Info info, File dir) throws IOException {
        String link = "https://github.com/" + REPO + "/releases/latest/download/"
            + URLEncoder.encode(info.asset, "UTF-8").replace("+", "%20");
        File part = new File(dir, info.asset + ".part");
        File out = new File(dir, info.asset);
        IOException last = null;
        for (int attempt = 1; attempt <= 3; attempt++) {
            try {
                HttpURLConnection c = open(link, 30000);
                if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
                InputStream in = c.getInputStream();
                FileOutputStream fos = new FileOutputStream(part);
                try {
                    byte[] buf = new byte[32 * 1024];
                    int n;
                    while ((n = in.read(buf)) > 0) fos.write(buf, 0, n);
                } finally {
                    fos.close();
                    in.close();
                }
                if (info.size > 0 && part.length() != info.size) throw new IOException("incomplete download");
                if (out.exists()) out.delete();
                if (!part.renameTo(out)) throw new IOException("could not save " + out);
                return out;
            } catch (IOException e) {
                last = e;
                try { Thread.sleep(2000L * attempt); } catch (InterruptedException ie) { break; }
            }
        }
        throw last != null ? last : new IOException("download failed");
    }

    // ------------------------------------------------------------ automatic check

    private static File cacheFile() {
        return new File(new File(System.getProperty("user.home"), ".ghm-update"), REPO.replace('/', '_') + ".txt");
    }

    private static Info readCache() {
        try {
            InputStream in = new java.io.FileInputStream(cacheFile());
            try { return parse(new String(readAll(in), UTF8)); } finally { in.close(); }
        } catch (Exception e) {
            return null;
        }
    }

    private static void writeCache(Info i) {
        try {
            File f = cacheFile();
            f.getParentFile().mkdirs();
            if (i == null) { f.delete(); return; }
            FileOutputStream o = new FileOutputStream(f);
            try { o.write(serialize(i).getBytes(UTF8)); } finally { o.close(); }
        } catch (Exception ignored) {
        }
    }

    /** Call once at the start of main(). Never blocks and never throws. */
    public static void auto() {
        try {
            Thread t = new Thread(new Runnable() {
                @Override public void run() { loop(); }
            }, "ghm-update");
            t.setDaemon(true);
            t.start();
        } catch (Throwable ignored) {
        }
    }

    private static void loop() {
        Info cached = readCache();
        if (cached != null && newer(cached)) tell(cached);
        int fails = 0;
        while (true) {
            try {
                Info i = check();
                if (i == null) {
                    writeCache(null);
                } else if (cached == null || !i.version.equals(cached.version)) {
                    writeCache(i);
                    tell(i);
                }
                return;
            } catch (Exception e) {
                fails++;
                if (fails > 6) return;
                try { Thread.sleep(Math.min(15000L << (fails - 1), 600000L)); } catch (InterruptedException ie) { return; }
            }
        }
    }

    private static String message(Info i) {
        String s = "Update available: version " + i.version + " (you have " + currentVersion() + ").";
        if (i.notes.length() > 0) s += "\n\nWhat's new:\n" + i.notes;
        return s;
    }

    private static void tell(final Info i) {
        if (GraphicsEnvironment.isHeadless()) {
            System.err.println(message(i) + "\nRun: java -cp <your jar> ghm.GhmUpdate update");
            return;
        }
        try {
            SwingUtilities.invokeLater(new Runnable() {
                @Override public void run() {
                    int r = JOptionPane.showConfirmDialog(null, message(i) + "\n\nDownload it now?",
                        "Update available", JOptionPane.YES_NO_OPTION);
                    if (r == JOptionPane.YES_OPTION) {
                        new Thread(new Runnable() {
                            @Override public void run() { downloadAndTell(i); }
                        }).start();
                    }
                }
            });
        } catch (Throwable t) {
            System.err.println(message(i));
        }
    }

    private static void downloadAndTell(Info i) {
        String text;
        try {
            File f = download(i, appDir());
            text = "Downloaded " + f.getName() + " to " + f.getParent() + ".\nClose this program and start the new file.";
        } catch (IOException e) {
            text = "Download failed: " + e.getMessage() + ". Please try again later.";
        }
        final String shown = text;
        try {
            SwingUtilities.invokeLater(new Runnable() {
                @Override public void run() { JOptionPane.showMessageDialog(null, shown, "Update", JOptionPane.INFORMATION_MESSAGE); }
            });
        } catch (Throwable t) {
            System.err.println(shown);
        }
    }

    public static void main(String[] args) {
        try {
            Info i = check();
            if (i == null) {
                System.out.println("You are on the latest version (" + currentVersion() + ").");
                return;
            }
            System.out.println(message(i));
            if (args.length > 0 && "update".equals(args[0])) {
                File f = download(i, appDir());
                System.out.println("Downloaded " + f.getAbsolutePath() + ". Close this program and start the new file.");
            }
        } catch (Exception e) {
            System.out.println("Could not check for updates: " + e.getMessage());
        }
    }
}
