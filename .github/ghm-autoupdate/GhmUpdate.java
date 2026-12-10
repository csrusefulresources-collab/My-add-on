package ghm;

import java.awt.BorderLayout;
import java.awt.Dimension;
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
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.swing.JLabel;
import javax.swing.JOptionPane;
import javax.swing.JPanel;
import javax.swing.JScrollPane;
import javax.swing.JTextArea;
import javax.swing.SwingUtilities;

/**
 * GitHub Manager Auto Update for Java and Kotlin (JVM) programs (kit version 7). JDK only, no libraries.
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
        public String sha256 = "";
        public String base = "";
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
        info.sha256 = m.get("sha256") != null ? m.get("sha256").trim() : "";
        return info;
    }

    private static String serialize(Info i) {
        return "versionName=" + i.version + "\nasset=" + i.asset + "\nsize=" + i.size + "\nsha256=" + i.sha256 + "\nwhatsNew=" + escape(i.notes) + "\n";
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

    /** Beta versions: set the system property ghm.beta=true (or the environment variable GHM_CHANNEL=beta). */
    private static boolean beta() {
        return "true".equalsIgnoreCase(System.getProperty("ghm.beta")) || "beta".equalsIgnoreCase(System.getenv("GHM_CHANNEL"));
    }

    private static Info fetchFrom(String base) throws IOException {
        HttpURLConnection c = open(base + "update.txt", 20000);
        int code = c.getResponseCode();
        if (code == 404) return null;
        if (code != 200) throw new IOException("HTTP " + code);
        InputStream in = c.getInputStream();
        try {
            Info i = parse(new String(readAll(in), UTF8));
            if (i != null) i.base = base;
            return i;
        } finally {
            in.close();
        }
    }

    /** Latest release (stable, and beta when switched on) or null when there is none yet. Throws on network errors. */
    public static Info fetch() throws IOException {
        Info stable = fetchFrom("https://github.com/" + REPO + "/releases/latest/download/");
        if (!beta()) return stable;
        Info b = null;
        try {
            b = fetchFrom("https://github.com/" + REPO + "/releases/download/beta/");
        } catch (IOException ignored) {
        }
        if (b != null && (stable == null || cmp(b.version, stable.version) > 0)) return b;
        return stable;
    }

    private static int cmp(String x, String y) {
        int[] a = nums(x);
        int[] b = nums(y);
        for (int i = 0; i < a.length; i++) {
            if (a[i] != b[i]) return a[i] > b[i] ? 1 : -1;
        }
        return 0;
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

    private static String sha256Of(File f) throws IOException {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            java.io.FileInputStream in = new java.io.FileInputStream(f);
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
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IOException(e.getMessage());
        }
    }

    /** Downloads the new file into dir and returns it. */
    public static File download(Info info, File dir) throws IOException {
        String root = info.base.length() > 0 ? info.base : "https://github.com/" + REPO + "/releases/latest/download/";
        String link = root + URLEncoder.encode(info.asset, "UTF-8").replace("+", "%20");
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
                if (info.sha256.length() == 64 && !info.sha256.equalsIgnoreCase(sha256Of(part))) {
                    part.delete();
                    throw new IOException("the downloaded file is damaged (checksum does not match)");
                }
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
                    JPanel panel = new JPanel(new BorderLayout(0, 8));
                    panel.add(new JLabel("Version " + i.version + " is available. You have " + currentVersion() + "."), BorderLayout.NORTH);
                    if (i.notes.length() > 0) {
                        JTextArea area = new JTextArea("What's new:\n" + i.notes, 10, 48);
                        area.setEditable(false);
                        area.setLineWrap(true);
                        area.setWrapStyleWord(true);
                        area.setCaretPosition(0);
                        JScrollPane scroll = new JScrollPane(area);
                        scroll.setPreferredSize(new Dimension(520, 220));
                        panel.add(scroll, BorderLayout.CENTER);
                    }
                    Object[] options = {"Later", "Update"};
                    int r = JOptionPane.showOptionDialog(null, panel, "Update available", JOptionPane.DEFAULT_OPTION,
                        JOptionPane.QUESTION_MESSAGE, null, options, options[1]);
                    if (r == 1) {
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
