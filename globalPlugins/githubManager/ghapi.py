# -*- coding: UTF-8 -*-
"""Networking, GitHub logic and helpers for the GitHub Manager add-on. No GUI code here."""
import os
import re
import json
import time
import base64
import shutil
import secrets
import subprocess
import urllib.request
import urllib.parse
import urllib.error

API = "https://api.github.com"
WF = "build-apk.yml"
SIGN_SECRETS = ("KEYSTORE_BASE64", "KEYSTORE_PASSWORD", "KEY_ALIAS", "KEY_PASSWORD")
DEFMSG = "Update from GitHub Manager"
MAX_UPLOAD = 40 * 1048576
MAX_FOLDER_FILES = 1000
TOKEN_URL = ("https://github.com/settings/tokens/new?scopes=repo,workflow,delete_repo,"
             "read:user,read:org,user:follow&description=GitHub+Manager+NVDA")


# ----------------------------------------------------------------------------
# Folders
# ----------------------------------------------------------------------------
def download_dir():
    d = os.path.join(os.path.expanduser("~"), "Downloads", "GitHubManager")
    os.makedirs(d, exist_ok=True)
    return d


def apk_dir():
    d = os.path.join(download_dir(), "APK")
    os.makedirs(d, exist_ok=True)
    return d


def key_dir():
    d = os.path.join(download_dir(), "Keystore")
    os.makedirs(d, exist_ok=True)
    return d


# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
class Settings(object):
    def __init__(self):
        self.token = ""
        self.user = ""
        self.sort = "pushed"
        self.pins = set()
        self.key_path = ""
        self.key_alias = ""
        self.key_pass = ""
        self.key_ver = ""
        self.synced = {}
        # not saved
        self.repos = None
        self.q = ""
        self.sq = ""
        self.skind = "repos"
        self.sres = []
        self.stotal = 0
        self.spage = 1
        self.shas = False
        self.path = self._path()

    @staticmethod
    def _path():
        base = None
        try:
            import globalVars
            base = globalVars.appArgs.configPath
        except Exception:
            base = None
        if not base:
            base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "GitHubManager")
        d = os.path.join(base, "githubManager")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "settings.json")

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                t = json.load(f)
        except Exception:
            return
        self.token = t.get("token", "") or ""
        self.user = t.get("user", "") or ""
        self.sort = t.get("sort", "pushed") or "pushed"
        self.pins = set(t.get("pins", []) or [])
        self.key_path = t.get("key_path", "") or ""
        self.key_alias = t.get("key_alias", "") or ""
        self.key_pass = t.get("key_pass", "") or ""
        self.key_ver = t.get("key_ver", "") or ""
        self.synced = dict(t.get("synced", {}) or {})

    def save(self):
        t = {
            "token": self.token, "user": self.user, "sort": self.sort,
            "pins": sorted(self.pins), "key_path": self.key_path,
            "key_alias": self.key_alias, "key_pass": self.key_pass,
            "key_ver": self.key_ver, "synced": self.synced,
        }
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(t, f)
        except Exception:
            pass

    def has_key(self):
        return bool(self.key_path and self.key_alias and self.key_pass and os.path.isfile(self.key_path))

    def is_pinned(self, full):
        return full in self.pins

    def toggle_pin(self, full):
        if full in self.pins:
            self.pins.discard(full)
        else:
            self.pins.add(full)
        self.save()


# ----------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect())


class Resp(object):
    def __init__(self, code, raw=b""):
        self.code = code
        if isinstance(raw, str):
            self.text = raw
            self.raw = raw.encode("utf-8", "replace")
        else:
            self.raw = raw or b""
            self.text = self.raw.decode("utf-8", "replace")
        self._data = None
        self._parsed = False

    @property
    def ok(self):
        return 200 <= self.code < 300

    @property
    def data(self):
        if not self._parsed:
            self._parsed = True
            try:
                self._data = json.loads(self.text) if self.text else None
            except Exception:
                self._data = None
        return self._data


def http(method, url, token="", body=None, accept=None, timeout=90, dest=None,
         progress=None, stop=None):
    """One HTTP call. Redirects are followed by hand so the token is never sent to another host."""
    method = method.upper()
    data = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
    elif method in ("POST", "PUT", "PATCH"):
        data = b""
    orig_host = urllib.parse.urlparse(url).netloc
    cur, m, redirects = url, method, 0
    try:
        while True:
            req = urllib.request.Request(cur, data=data if redirects == 0 else None, method=m)
            req.add_header("User-Agent", "GitHubManager-NVDA")
            req.add_header("Accept", accept or "application/vnd.github+json")
            req.add_header("X-GitHub-Api-Version", "2022-11-28")
            if token and urllib.parse.urlparse(cur).netloc == orig_host:
                req.add_header("Authorization", "Bearer " + token)
            if data is not None and redirects == 0:
                req.add_header("Content-Type", "application/json")
            try:
                resp = _opener.open(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location")
                    try:
                        e.close()
                    except Exception:
                        pass
                    if not loc or redirects >= 5:
                        return Resp(e.code, "Redirect failed")
                    cur = urllib.parse.urljoin(cur, loc)
                    m = "GET"
                    redirects += 1
                    continue
                try:
                    raw = e.read()
                except Exception:
                    raw = b""
                return Resp(e.code, raw)
            with resp:
                code = resp.status
                if dest and code == 200:
                    total = int(resp.headers.get("Content-Length") or 0)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    tmp = dest + ".part"
                    got = 0
                    with open(tmp, "wb") as f:
                        while True:
                            if stop and stop():
                                break
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            got += len(chunk)
                            if progress:
                                progress(got, total)
                    if stop and stop():
                        try:
                            os.remove(tmp)
                        except Exception:
                            pass
                        return Resp(0, "Stopped")
                    if total and got < total:
                        try:
                            os.remove(tmp)
                        except Exception:
                            pass
                        return Resp(0, "Download incomplete: %d of %d bytes" % (got, total))
                    os.replace(tmp, dest)
                    return Resp(200, dest)
                return Resp(code, resp.read())
    except Exception as e:
        return Resp(0, str(e))


class Gh(object):
    def __init__(self, settings):
        self.s = settings

    def req(self, method, path, body=None, accept=None, **kw):
        url = path if path.startswith("http") else API + path
        return http(method, url, self.s.token, body, accept, **kw)

    def fetch_all(self, path, max_pages=10):
        out = []
        r = None
        for n in range(1, max_pages + 1):
            r = self.req("GET", path + ("&" if "?" in path else "?") + "per_page=100&page=%d" % n)
            if not r.ok or not isinstance(r.data, list):
                return None, r
            out.extend(r.data)
            if len(r.data) < 100:
                break
        return out, r


def err_text(r):
    d = r.data if isinstance(r.data, dict) else {}
    if r.code == 0:
        return "Network error: " + str(r.text)
    if r.code == 401:
        return "Token invalid or expired. Log out and login again."
    msg = d.get("message") or str(r.text or "")[:200]
    if r.code == 403 and "rate limit" in str(msg).lower():
        return "GitHub API rate limit reached. Wait a few minutes and try again."
    extra = ""
    errs = d.get("errors")
    if isinstance(errs, list) and errs:
        e = errs[0]
        extra = " (%s)" % (e.get("message") or e.get("code") if isinstance(e, dict) else e)
    return "GitHub error %s: %s%s" % (r.code, msg, extra)


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def urlenc(s):
    return urllib.parse.quote(str(s), safe="")


def enc_path(p):
    return "/".join(urlenc(seg) for seg in str(p).split("/") if seg)


def fmt_size(n):
    try:
        n = int(n or 0)
    except Exception:
        n = 0
    if n < 1024:
        return "%d bytes" % n
    if n < 1048576:
        return "%.1f KB" % (n / 1024.0)
    return "%.1f MB" % (n / 1048576.0)


def short(d):
    return str(d or "")[:10]


def safe_name(s):
    return re.sub(r"[^\w.\-]", "_", str(s))


def repo_line(r, pinned=False):
    return "%s%s%s%s, updated %s" % (
        "Pinned, " if pinned else "", r.get("full_name"),
        ", Private" if r.get("private") else ", Public",
        ", Archived" if r.get("archived") else "",
        short(r.get("pushed_at") or r.get("updated_at")))


TEXT_EXT = set(("lua py java kt kts js jsx ts tsx json xml html htm css scss md txt c cpp cc h hpp cs go rs sh bat cmd "
                "ps1 yml yaml gradle properties ini cfg conf toml php rb swift sql pro spec csv tsv gitignore gitattributes "
                "cmake mk dart vue svg ahk au3 vbs reg log rst tex pl lock").split())
BIN_EXT = set("apk xapk apks aab exe msi zip rar 7z jar dmg deb rpm appimage nvda-addon iso gz tar tgz".split())
TEXT_NAMES = set("readme license makefile dockerfile gradlew procfile copying changelog".split())
FILTER_EXTS = {
    "apk": set("apk xapk apks aab".split()),
    "exe": set("exe msi".split()),
    "nvda": set(["nvda-addon"]),
    "zip": set("zip rar 7z gz tar tgz".split()),
}


def ext_of(name):
    m = re.search(r"\.([\w\-]+)$", str(name).lower())
    return m.group(1) if m else None


def is_text_file(name):
    n = str(name).split("/")[-1].lower()
    e = ext_of(n)
    return bool((e and e in TEXT_EXT) or n in TEXT_NAMES)


def is_download_file(name):
    e = ext_of(name)
    return e is not None and e in BIN_EXT


def owner_of(full):
    return str(full).split("/")[0]


def collect_folder(path, prefix, out):
    try:
        names = sorted(os.listdir(path))
    except Exception:
        return
    for n in names:
        if len(out) >= MAX_FOLDER_FILES:
            return
        p = os.path.join(path, n)
        if os.path.isdir(p):
            collect_folder(p, prefix + "/" + n, out)
        elif os.path.isfile(p):
            out.append({"abs": p, "rel": prefix + "/" + n})


# ----------------------------------------------------------------------------
# Workflow file for building APKs
# ----------------------------------------------------------------------------
def build_yaml(kind, dir_, branch, mode):
    dir_ = dir_ or "."
    is_signed = (mode == "signed_release")
    is_rel = mode in ("release", "signed_release")
    L = []
    add = L.append
    add("name: Build APK")
    add("on:")
    add("  workflow_dispatch:")
    add("jobs:")
    add("  build:")
    add("    runs-on: ubuntu-latest")
    add("    permissions:")
    add("      contents: write")
    add("    steps:")
    add("      - uses: actions/checkout@v4")

    def java():
        add("      - uses: actions/setup-java@v4")
        add("        with:")
        add("          distribution: temurin")
        add("          java-version: '17'")

    if kind == "gradle":
        java()
        add("      - uses: gradle/actions/setup-gradle@v4")
        add("      - name: Build APK")
        add('        working-directory: "%s"' % dir_)
        add("        run: |")
        task = "assembleRelease" if is_rel else "assembleDebug"
        add("          if [ -f gradlew ]; then chmod +x gradlew; ./gradlew %s --no-daemon; else gradle %s --no-daemon; fi" % (task, task))
    elif kind == "flutter":
        java()
        add("      - uses: subosito/flutter-action@v2")
        add("        with:")
        add("          channel: stable")
        add("      - name: Build APK")
        add('        working-directory: "%s"' % dir_)
        add("        run: |")
        add("          flutter pub get")
        add("          flutter build apk --release" if is_rel else "          flutter build apk --debug")
    else:
        add("      - name: Build with Buildozer")
        add("        uses: ArtemSBulgakov/buildozer-action@v1")
        add("        with:")
        add("          command: buildozer android release" if is_rel else "          command: buildozer android debug")
        add("          buildozer_version: stable")
        add('          workdir: "%s"' % dir_)

    def collect():
        add("          find . -type f -name '*.apk' \\( -path '*/outputs/*' -o -path '*/bin/*' \\) -not -path './APK/*' -not -path './.git/*' -print0 > /tmp/apk_list")
        add("          if [ ! -s /tmp/apk_list ]; then find . -type f -name '*.apk' -not -path './APK/*' -not -path './.git/*' -print0 > /tmp/apk_list; fi")
        add("          if [ ! -s /tmp/apk_list ]; then echo 'No APK file was produced by the build'; exit 1; fi")

    if is_signed:
        add("      - name: Sign Release APK")
        add("        env:")
        add("          KEYSTORE_BASE64: ${{ vars.KEYSTORE_BASE64 || secrets.KEYSTORE_BASE64 }}")
        add("          KEYSTORE_PASSWORD: ${{ vars.KEYSTORE_PASSWORD || secrets.KEYSTORE_PASSWORD }}")
        add("          KEY_ALIAS: ${{ vars.KEY_ALIAS || secrets.KEY_ALIAS }}")
        add("          KEY_PASSWORD: ${{ vars.KEY_PASSWORD || secrets.KEY_PASSWORD }}")
        add("        run: |")
        add('          if [ -z "$KEYSTORE_BASE64" ] || [ -z "$KEYSTORE_PASSWORD" ] || [ -z "$KEY_ALIAS" ] || [ -z "$KEY_PASSWORD" ]; then')
        add('            echo "Signing setup is missing. Open Signing Key Setup in GitHub Manager and tap Auto Setup."')
        add("            exit 1")
        add("          fi")
        add('          echo "$KEYSTORE_BASE64" | tr -d "[:space:]" | base64 -d > /tmp/release.keystore')
        add('          KS_TYPE="JKS"')
        add('          if [ "$(od -An -tx1 -N1 /tmp/release.keystore | tr -d "[:space:]")" = "30" ]; then KS_TYPE="PKCS12"; fi')
        add('          if ! keytool -list -keystore /tmp/release.keystore -storetype "$KS_TYPE" -storepass "$KEYSTORE_PASSWORD" -alias "$KEY_ALIAS" > /dev/null 2>&1; then')
        add('            echo "The saved keystore password or alias does not match the keystore file. Open My Signing Key in GitHub Manager and create a new key, then run Auto Setup again."')
        add("            exit 1")
        add("          fi")
        add('          BT_DIR=$(ls -d "${ANDROID_HOME:-$ANDROID_SDK_ROOT}"/build-tools/* 2>/dev/null | sort -V | tail -n 1)')
        add('          if [ -z "$BT_DIR" ]; then echo "Android build-tools not found"; exit 1; fi')
        add("          rm -rf /tmp/signed_apks && mkdir -p /tmp/signed_apks")
        collect()
        add('          while IFS= read -r -d "" apk; do')
        add('            BASE=$(basename "$apk" .apk)')
        add('            BASE="${BASE%-unsigned}"')
        add('            "$BT_DIR/zipalign" -f -p 4 "$apk" "/tmp/${BASE}-aligned.apk"')
        add('            "$BT_DIR/apksigner" sign --ks /tmp/release.keystore --ks-type "$KS_TYPE" --ks-pass env:KEYSTORE_PASSWORD --ks-key-alias "$KEY_ALIAS" --key-pass env:KEY_PASSWORD --out "/tmp/signed_apks/${BASE}-signed.apk" "/tmp/${BASE}-aligned.apk"')
        add('            "$BT_DIR/apksigner" verify "/tmp/signed_apks/${BASE}-signed.apk"')
        add("          done < /tmp/apk_list")
        add("          rm -f /tmp/release.keystore")
        add("          ls /tmp/signed_apks/*.apk")
    add("      - name: Save APK in the APK folder")
    add("        run: |")
    add('          git config --global --add safe.directory "$GITHUB_WORKSPACE"')
    if is_signed:
        add("          git checkout -- . || true")
        add("          rm -rf APK && mkdir -p APK")
        add("          cp /tmp/signed_apks/*.apk APK/")
    else:
        add("          rm -rf /tmp/apks && mkdir -p /tmp/apks")
        collect()
        add('          while IFS= read -r -d "" apk; do cp "$apk" /tmp/apks/; done < /tmp/apk_list')
        add("          git checkout -- . || true")
        add("          rm -rf APK && mkdir -p APK")
        add("          cp /tmp/apks/*.apk APK/")
    add('          git config user.name "github-actions[bot]"')
    add('          git config user.email "github-actions[bot]@users.noreply.github.com"')
    add("          git add -A -f APK")
    add('          git commit -m "Add built APK [skip ci]" || echo "Nothing new to commit"')
    add('          git pull --rebase --autostash origin "%s" || true' % branch)
    add('          git push origin "HEAD:refs/heads/%s"' % branch)
    add("      - uses: actions/upload-artifact@v4")
    add("        with:")
    art = "app-release-signed" if is_signed else ("app-release" if is_rel else "app-debug")
    add('          name: "%s"' % art)
    add('          path: "APK/*.apk"')
    add("          if-no-files-found: warn")
    return "\n".join(L) + "\n"


def detect_project(tree):
    best = {}

    def consider(kind, d):
        depth = d.count("/") + (0 if d == "" else 1)
        if kind not in best or depth < best[kind][1]:
            best[kind] = (d, depth)

    for it in tree:
        if it.get("type") == "blob" and not str(it.get("path", "")).startswith("APK/"):
            p = it["path"]
            if "/" in p:
                d, name = p.rsplit("/", 1)
            else:
                d, name = "", p
            if name == "pubspec.yaml":
                consider("flutter", d)
            elif name == "buildozer.spec":
                consider("buildozer", d)
            elif name in ("settings.gradle", "settings.gradle.kts"):
                consider("gradle", d)
            elif name in ("build.gradle", "build.gradle.kts", "gradlew"):
                consider("gradle_weak", d)
    if "flutter" in best:
        return "flutter", best["flutter"][0]
    if "buildozer" in best:
        return "buildozer", best["buildozer"][0]
    if "gradle" in best:
        return "gradle", best["gradle"][0]
    if "gradle_weak" in best:
        return "gradle", best["gradle_weak"][0]
    return None, ""


# ----------------------------------------------------------------------------
# Files in a repository
# ----------------------------------------------------------------------------
def put_text(gh, full, path, branch, text, msg, sha=None):
    ep = "/repos/%s/contents/%s" % (full, enc_path(path))
    if sha is None:
        r = gh.req("GET", ep + "?ref=" + urlenc(branch))
        if r.ok and isinstance(r.data, dict):
            sha = r.data.get("sha")
    body = {"message": msg, "content": base64.b64encode(text.encode("utf-8")).decode("ascii"), "branch": branch}
    if sha:
        body["sha"] = sha
    return gh.req("PUT", ep, body)


def _retryable(code):
    return code == 0 or code == 403 or code == 429 or code >= 500


def _with_retry(fn, say, name):
    attempt = 1
    while True:
        r = fn()
        if r.ok or not _retryable(r.code) or attempt >= 3:
            return r
        attempt += 1
        say("Retrying %s, attempt %d" % (name, attempt))
        time.sleep(3)


def upload_files(gh, full, branch, dir_, msg, files, say, stopped):
    """Uploads the files in one commit (or one by one into an empty repository)."""
    base = "/repos/" + full

    def rpath(f):
        p = (dir_ + "/" if dir_ else "") + f["rel"]
        return p.replace("\\", "/").lstrip("/")

    good = [f for f in files if os.path.isfile(f["abs"]) and os.access(f["abs"], os.R_OK)]
    if len(good) < len(files):
        say("%d unreadable files skipped" % (len(files) - len(good)))
    files = good
    if not files:
        return False, "No readable files to upload."

    def b64(path):
        with open(path, "rb") as fh:
            return base64.b64encode(fh.read()).decode("ascii")

    ref = gh.req("GET", base + "/git/ref/heads/" + enc_path(branch))
    if not ref.ok or not isinstance(ref.data, dict) or not ref.data.get("object"):
        if ref.code in (404, 409):
            empty = True
            for i, f in enumerate(files):
                if stopped():
                    return False, "Stopped"
                rp = rpath(f)
                say("Uploading %d of %d: %s" % (i + 1, len(files), f["rel"]))
                ex = gh.req("GET", base + "/contents/%s?ref=%s" % (enc_path(rp), urlenc(branch)))
                sha = ex.data.get("sha") if ex.ok and isinstance(ex.data, dict) else None
                body = {"message": msg, "content": b64(f["abs"])}
                if not (empty and i == 0):
                    body["branch"] = branch
                if sha:
                    body["sha"] = sha
                r = _with_retry(lambda: gh.req("PUT", base + "/contents/" + enc_path(rp), body), say, f["rel"])
                if not r.ok:
                    return False, "Upload failed for %s: %s" % (f["rel"], err_text(r))
                empty = False
            return True, "%d files uploaded" % len(files)
        return False, err_text(ref)

    commit_sha = ref.data["object"]["sha"]
    c = gh.req("GET", base + "/git/commits/" + commit_sha)
    if not c.ok or not isinstance(c.data, dict):
        return False, err_text(c)
    base_tree = c.data["tree"]["sha"]
    entries, index = [], {}
    for i, f in enumerate(files):
        if stopped():
            return False, "Stopped"
        say("Uploading file %d of %d: %s" % (i + 1, len(files), f["rel"]))
        content = b64(f["abs"])
        r = _with_retry(lambda: gh.req("POST", base + "/git/blobs", {"content": content, "encoding": "base64"}),
                        say, f["rel"])
        if r.code != 201 or not isinstance(r.data, dict) or not r.data.get("sha"):
            return False, "Upload failed for %s: %s" % (f["rel"], err_text(r))
        rp = rpath(f)
        entry = {"path": rp, "mode": "100644", "type": "blob", "sha": r.data["sha"]}
        if rp in index:
            entries[index[rp]] = entry
        else:
            index[rp] = len(entries)
            entries.append(entry)
    say("Creating commit")
    t = gh.req("POST", base + "/git/trees", {"base_tree": base_tree, "tree": entries})
    if not t.ok:
        return False, err_text(t)
    cm = gh.req("POST", base + "/git/commits", {"message": msg, "tree": t.data["sha"], "parents": [commit_sha]})
    if not cm.ok:
        return False, err_text(cm)
    up = gh.req("PATCH", base + "/git/refs/heads/" + enc_path(branch), {"sha": cm.data["sha"]})
    if not up.ok:
        return False, err_text(up)
    return True, "%d files uploaded in one commit" % len(entries)


def delete_folder_scan(gh, full, branch, folder):
    r = gh.req("GET", "/repos/%s/git/trees/%s?recursive=1" % (full, urlenc(branch)))
    if not r.ok or not isinstance(r.data, dict) or not isinstance(r.data.get("tree"), list):
        return None, err_text(r)
    prefix = folder + "/"
    return [it for it in r.data["tree"] if it.get("type") == "blob" and it["path"].startswith(prefix)], ""


def delete_files(gh, full, branch, targets, say, stopped):
    for i, it in enumerate(targets):
        if stopped():
            return False, "Stopped"
        say("Deleting %d of %d: %s" % (i + 1, len(targets), it["path"]))
        r = gh.req("DELETE", "/repos/%s/contents/%s" % (full, enc_path(it["path"])),
                   {"message": "Delete " + it["path"], "sha": it["sha"], "branch": branch})
        if not r.ok:
            return False, err_text(r)
    return True, "Folder deleted"


# ----------------------------------------------------------------------------
# Downloads
# ----------------------------------------------------------------------------
def make_progress(say):
    state = {"last": -1}

    def progress(got, total):
        if total:
            pct = int(got * 100 / total)
            step = pct // 10
            if step != state["last"]:
                state["last"] = step
                say("Downloading %d percent, %s of %s" % (pct, fmt_size(got), fmt_size(total)))
        else:
            step = got // (5 * 1048576)
            if step != state["last"]:
                state["last"] = step
                say("Downloading, %s so far" % fmt_size(got))
    return progress


def download_file(gh, url, dest, accept, say, stopped):
    say("Downloading file")
    return gh.req("GET", url, accept=accept, dest=dest, progress=make_progress(say), stop=stopped, timeout=120)


def download_source(gh, full, branch, with_libs, say, stopped):
    """Whole source as ZIP. With libraries also every GitHub submodule as its own ZIP."""
    out_dir = os.path.join(download_dir(), safe_name(full))
    main = os.path.join(out_dir, "source_%s.zip" % safe_name(branch))
    r = download_file(gh, API + "/repos/%s/zipball/%s" % (full, urlenc(branch)), main, None, say, stopped)
    if not r.ok:
        return False, err_text(r)
    if not with_libs:
        return True, "Source code saved: " + main
    say("Main source saved. Looking for libraries")
    t = gh.req("GET", "/repos/%s/git/trees/%s?recursive=1" % (full, urlenc(branch)))
    subs = []
    if t.ok and isinstance(t.data, dict):
        for it in t.data.get("tree") or []:
            if it.get("type") == "commit":
                subs.append((str(it["path"]), str(it["sha"])))
    if not subs:
        return True, "Source code saved: %s. This repository has no extra libraries (submodules)." % main
    g = gh.req("GET", "/repos/%s/contents/.gitmodules?ref=%s" % (full, urlenc(branch)),
               accept="application/vnd.github.raw")
    urls = {}
    if g.ok:
        sec = None
        for line in g.text.replace("\r", "").split("\n"):
            if re.match(r"^\s*\[submodule", line):
                if sec and sec.get("path") and sec.get("url"):
                    urls[sec["path"]] = sec["url"]
                sec = {}
            elif sec is not None:
                m1 = re.match(r"^\s*path\s*=\s*(.*?)\s*$", line)
                if m1:
                    sec["path"] = m1.group(1)
                m2 = re.match(r"^\s*url\s*=\s*(.*?)\s*$", line)
                if m2:
                    sec["url"] = m2.group(1)
        if sec and sec.get("path") and sec.get("url"):
            urls[sec["path"]] = sec["url"]
    ok_count, notes = 0, []
    for i, (path, sha) in enumerate(subs):
        if stopped():
            break
        u = urls.get(path, "").rstrip("/")
        m = re.search(r"github\.com[:/]([^/]+)/([^/]+)$", u)
        if not m:
            notes.append("%s : not on GitHub or address unknown (%s)" % (path, u))
            continue
        o, rp = m.group(1), re.sub(r"\.git$", "", m.group(2))
        say("Downloading library %d of %d: %s" % (i + 1, len(subs), path))
        dest = os.path.join(out_dir, "libraries", "%s_%s.zip" % (safe_name(path), sha[:7]))
        r2 = gh.req("GET", API + "/repos/%s/%s/zipball/%s" % (o, rp, sha), dest=dest, stop=stopped, timeout=120)
        if r2.ok:
            ok_count += 1
        else:
            notes.append("%s : %s" % (path, err_text(r2)))
    msg = "Source saved in %s. Libraries downloaded: %d of %d" % (out_dir, ok_count, len(subs))
    if notes:
        try:
            with open(os.path.join(out_dir, "libraries_report.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(notes) + "\n")
        except Exception:
            pass
        msg += ". %d could not be downloaded, see libraries_report.txt" % len(notes)
    return True, msg


def person_downloads(gh, login, say, stopped):
    repos, r = gh.fetch_all("/users/%s/repos?sort=pushed" % urlenc(login), 1)
    if repos is None:
        return None, err_text(r)
    items = []
    n = min(len(repos), 20)
    for i in range(n):
        if stopped():
            break
        rp = repos[i]
        full, branch = rp["full_name"], rp.get("default_branch") or "main"
        say("Checking %d of %d: %s" % (i + 1, n, rp.get("name")))
        rr = gh.req("GET", "/repos/%s/releases?per_page=3" % full)
        if rr.ok and isinstance(rr.data, list):
            for rel in rr.data:
                for a in (rel.get("assets") or []):
                    items.append({"full": full, "name": str(a.get("name")), "size": a.get("size"),
                                  "url": a.get("url"), "accept": "application/octet-stream",
                                  "info": "release %s" % rel.get("tag_name")})
        tr = gh.req("GET", "/repos/%s/git/trees/%s?recursive=1" % (full, urlenc(branch)))
        if tr.ok and isinstance(tr.data, dict):
            cnt = 0
            for it in tr.data.get("tree") or []:
                if it.get("type") == "blob" and is_download_file(it["path"]) and cnt < 30:
                    cnt += 1
                    items.append({"full": full, "name": it["path"].split("/")[-1], "size": it.get("size"),
                                  "url": API + "/repos/%s/contents/%s?ref=%s" % (full, enc_path(it["path"]), urlenc(branch)),
                                  "accept": "application/vnd.github.raw", "info": it["path"]})
    return (items, len(repos)), ""


# ----------------------------------------------------------------------------
# Signing key (needs Java keytool, or an existing key file)
# ----------------------------------------------------------------------------
def find_keytool():
    exe = "keytool.exe" if os.name == "nt" else "keytool"
    cands = []
    jh = os.environ.get("JAVA_HOME")
    if jh:
        cands.append(os.path.join(jh, "bin", exe))
    p = shutil.which("keytool")
    if p:
        cands.append(p)
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        cands.append(os.path.join(base, "Android", "Android Studio", "jbr", "bin", exe))
        for sub in ("Java", "Eclipse Adoptium", "Microsoft", "Zulu", "AdoptOpenJDK", "BellSoft", "Amazon Corretto"):
            root = os.path.join(base, sub)
            if os.path.isdir(root):
                try:
                    for d in os.listdir(root):
                        cands.append(os.path.join(root, d, "bin", exe))
                except Exception:
                    pass
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def _run(cmd):
    flags = 0x08000000 if os.name == "nt" else 0
    return subprocess.run(cmd, capture_output=True, text=True, creationflags=flags, timeout=120)


def rand_pass(n=14):
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(chars) for _ in range(n))


def make_keystore(dest, alias, password, cn):
    kt = find_keytool()
    if not kt:
        return False, ("Java keytool was not found on this computer. Install Java (JDK), or use an existing key "
                       "file (for example the one made by the phone app).")
    cn = re.sub(r"[^\w .\-]", "", cn or "") or "Developer"
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        r = _run([kt, "-genkeypair", "-keystore", dest, "-storetype", "PKCS12", "-storepass", password,
                  "-keypass", password, "-alias", alias, "-keyalg", "RSA", "-keysize", "2048",
                  "-validity", "10000", "-dname", "CN=%s, O=%s, C=PK" % (cn, cn)])
    except Exception as e:
        return False, str(e)
    if r.returncode != 0 or not os.path.isfile(dest):
        return False, (r.stderr or r.stdout or "keytool failed").strip()
    return True, dest


def check_keystore(path, password, alias):
    """True / False, or None when keytool is not available to check."""
    kt = find_keytool()
    if not kt:
        return None
    for st in ("PKCS12", "JKS"):
        try:
            r = _run([kt, "-list", "-keystore", path, "-storetype", st, "-storepass", password, "-alias", alias])
        except Exception:
            return None
        if r.returncode == 0:
            return True
    return False


def signing_values(st):
    if not st.has_key():
        raise RuntimeError("Create your signing key first.")
    with open(st.key_path, "rb") as f:
        raw = f.read()
    if len(raw) > 524288:
        raise RuntimeError("Keystore file is larger than 512 KB")
    return {
        "KEYSTORE_BASE64": base64.b64encode(raw).decode("ascii"),
        "KEYSTORE_PASSWORD": st.key_pass,
        "KEY_ALIAS": st.key_alias,
        "KEY_PASSWORD": st.key_pass,
    }


def _set_var(gh, full, name, value):
    base = "/repos/%s/actions/variables" % full
    r = gh.req("PATCH", base + "/" + name, {"name": name, "value": value})
    if r.ok:
        return r
    gh.req("DELETE", base + "/" + name)
    return gh.req("POST", base, {"name": name, "value": value})


def configure_signing(gh, st, full, say):
    """Saves the signing data in the repository (private repositories only)."""
    if not st.has_key():
        return False, "Create your signing key first."
    say("Checking signing setup")
    r = gh.req("GET", "/repos/" + full)
    if not r.ok or not isinstance(r.data, dict):
        return False, err_text(r)
    private = bool(r.data.get("private"))
    secrets_set, vars_set = set(), set()
    rs = gh.req("GET", "/repos/%s/actions/secrets?per_page=100" % full)
    if rs.ok and isinstance(rs.data, dict):
        secrets_set = set(x.get("name") for x in rs.data.get("secrets") or [])
    rv = gh.req("GET", "/repos/%s/actions/variables?per_page=100" % full)
    if rv.ok and isinstance(rv.data, dict):
        vars_set = set(x.get("name") for x in rv.data.get("variables") or [])
    missing = [n for n in SIGN_SECRETS if n not in secrets_set and n not in vars_set]
    fresh = bool(st.key_ver) and st.synced.get(full) == st.key_ver
    if not missing and fresh:
        return True, "Signing is configured"
    if not private:
        return False, ("Signed release builds need a private repository, because the signing data is stored "
                       "in the repository settings. Make the repository private (Menu, Permissions and sharing) "
                       "or build a Debug APK.")
    vals = signing_values(st)
    for i, n in enumerate(SIGN_SECRETS):
        say("Saving signing setup %d of %d" % (i + 1, len(SIGN_SECRETS)))
        rr = _set_var(gh, full, n, vals[n])
        if not rr.ok:
            return False, err_text(rr)
    for n in SIGN_SECRETS:
        if n in secrets_set:
            gh.req("DELETE", "/repos/%s/actions/secrets/%s" % (full, n))
    st.synced[full] = st.key_ver
    st.save()
    return True, "Signing configured automatically"


# ----------------------------------------------------------------------------
# APK build
# ----------------------------------------------------------------------------
def run_log(gh, full, run_id):
    base = "/repos/" + full
    r = gh.req("GET", base + "/actions/runs/%s/jobs" % run_id)
    jid, jname = None, ""
    if r.ok and isinstance(r.data, dict):
        for j in r.data.get("jobs") or []:
            if jid is None or j.get("conclusion") == "failure":
                jid, jname = j.get("id"), j.get("name")
    if jid is None:
        return None, "Could not load job log. Open the run in your browser."
    lg = gh.req("GET", base + "/actions/jobs/%s/logs" % jid, accept="application/vnd.github+json")
    if not lg.ok:
        return None, err_text(lg)
    lines = lg.text.replace("\r", "").split("\n")
    return "Build log: %s\n\nLast lines of log:\n%s" % (jname, "\n".join(lines[-300:])), ""


def auto_build(gh, st, full, branch, mode, say, stopped):
    """Returns ('apks', [paths]) / ('log', text) / ('error', message) / ('stopped', '')."""
    base = "/repos/" + full
    say("Setting repository permissions")
    gh.req("PUT", base + "/actions/permissions", {"enabled": True, "allowed_actions": "all"})
    gh.req("PUT", base + "/actions/permissions/workflow",
           {"default_workflow_permissions": "write", "can_approve_pull_request_reviews": False})
    if stopped():
        return "stopped", ""
    say("Scanning repository project type")
    r = gh.req("GET", base + "/git/trees/%s?recursive=1" % urlenc(branch))
    if not r.ok or not isinstance(r.data, dict) or not isinstance(r.data.get("tree"), list):
        if r.code in (404, 409):
            return "error", "Repository is empty. Attach project files first."
        return "error", err_text(r)
    kind, d = detect_project(r.data["tree"])
    if not kind:
        return "error", "No Android Gradle, Flutter, or Kivy project found in this repository."
    say("Detected %s project. Updating build workflow" % kind)
    pr = put_text(gh, full, ".github/workflows/" + WF, branch, build_yaml(kind, d, branch, mode or "debug"),
                  "Update APK build workflow")
    if not pr.ok:
        return "error", err_text(pr)
    old = 0
    r = gh.req("GET", base + "/actions/runs?per_page=1")
    if r.ok and isinstance(r.data, dict) and r.data.get("workflow_runs"):
        old = r.data["workflow_runs"][0].get("id") or 0
    say("Starting build workflow")
    for tries in range(1, 9):
        if stopped():
            return "stopped", ""
        r = gh.req("POST", base + "/actions/workflows/%s/dispatches" % WF, {"ref": branch})
        if r.ok:
            break
        if r.code in (404, 422) and tries < 8:
            say("Waiting for GitHub to register workflow, attempt %d" % tries)
            time.sleep(4)
            continue
        return "error", err_text(r)
    run = None
    for _ in range(26):
        if stopped():
            return "stopped", ""
        r = gh.req("GET", base + "/actions/runs?per_page=10&event=workflow_dispatch")
        if r.ok and isinstance(r.data, dict):
            for x in r.data.get("workflow_runs") or []:
                if (x.get("id") or 0) > old and (WF in str(x.get("path") or "") or x.get("name") == "Build APK"):
                    run = x
                    break
        if run:
            break
        time.sleep(4)
    if not run:
        return "error", "Build did not start. Check the Actions screen."
    run_id = run["id"]
    t0 = time.time()
    while True:
        if stopped():
            return "stopped", ""
        r = gh.req("GET", base + "/actions/runs/%s" % run_id)
        if r.ok and isinstance(r.data, dict):
            if r.data.get("status") == "completed":
                if r.data.get("conclusion") == "success":
                    break
                text, err = run_log(gh, full, run_id)
                return ("log", text) if text else ("error", err)
            say("Building APK, status %s, %d minutes elapsed" % (r.data.get("status"), (time.time() - t0) // 60))
        if time.time() - t0 > 3600:
            return "error", "Stopped waiting after one hour. Check Actions to see status."
        for _ in range(10):
            if stopped():
                return "stopped", ""
            time.sleep(1)
    say("Build finished. Downloading APK")
    r = gh.req("GET", base + "/contents/APK?ref=" + urlenc(branch))
    items = []
    if r.ok and isinstance(r.data, list):
        items = [it for it in r.data if it.get("type") == "file" and str(it.get("name")).lower().endswith(".apk")]
    if not items:
        return "error", "Build finished, but no APK was found in the APK folder."
    saved = []
    for i, it in enumerate(items):
        say("Downloading APK %d of %d: %s" % (i + 1, len(items), it.get("name")))
        dest = os.path.join(apk_dir(), safe_name(full) + "_" + safe_name(it["name"]))
        dr = gh.req("GET", base + "/contents/%s?ref=%s" % (enc_path(it["path"]), urlenc(branch)),
                    accept="application/vnd.github.raw", dest=dest, progress=make_progress(say),
                    stop=stopped, timeout=120)
        if not dr.ok:
            return "error", err_text(dr)
        saved.append(dest)
    return "apks", saved


def change_key_password(path, alias, old, new):
    """Changes the store and key password of a PKCS12 keystore with keytool. Returns (ok, message)."""
    kt = find_keytool()
    if not kt:
        return False, "Java keytool was not found on this computer."
    try:
        r = _run([kt, "-storepasswd", "-keystore", path, "-storetype", "PKCS12", "-storepass", old, "-new", new])
    except Exception as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "keytool failed").strip()
    return True, "Password changed"
