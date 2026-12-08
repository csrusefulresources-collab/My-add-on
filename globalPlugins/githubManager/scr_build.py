# -*- coding: UTF-8 -*-
"""Login, APK builds, signing key, build actions, My APKs, settings and about."""
import os
import time

import wx

from . import ghapi as G
from .scr_repo import branch_of

USER_GUIDE = """GitHub Manager for NVDA - User Guide
Created by syed wajeeh ul hassan naqvi
Developer contact (WhatsApp / phone): +923116674054

Open it with Control+Shift+G from anywhere. Press Escape or Alt+Left to go back, F5 to refresh the screen.

1. Login
- Press "Open GitHub token page". GitHub opens in your browser with the needed permissions already selected
  (repo, workflow, delete_repo, read:user, read:org, user:follow). Choose an expiry (No expiration is easiest),
  press Generate token and copy the token.
- Come back, press Paste (or type the token) and press Login. The token is stored only on this computer.

2. Home
- Search, Clear, Sort and Refresh work on the repository list. Press Enter on a repository to open its files,
  or press the Applications key (or the Menu button) for pin, builds, signing, commits, releases, branches,
  sharing, ZIP download, edit and delete.
- Search GitHub and Following are at the top.

3. Attach (upload)
- Inside a repository press Attach. Choose files or a whole folder. The files are uploaded at once, in one commit.
  There is no commit message question.

4. Signing key and signed APKs
- Build APK, then Signed Release. If you have no key yet the add-on creates one with Java keytool (if Java is installed)
  or you can pick an existing .p12 / .jks file and type its password.
- Private repositories get the signing data automatically. Public repositories cannot store it safely, use Debug there.
- Built APKs are saved in Downloads\\GitHubManager\\APK (My APKs).

5. Search, follow, downloads and source code
- Search GitHub finds repositories and people. Open a repository for Downloads (releases, APK, EXE, NVDA add-on, ZIP),
  Source code with Copy All, Browse all files, the complete source ZIP, and a ZIP that also includes the libraries
  (git submodules) the project uses.
- Open a person to Follow or Unfollow them, see their repositories and use Latest downloads.
- Following lists everyone you follow.

6. Deleting a repository
- Menu, Delete repository, then answer Yes once. You do not type the name.

Downloaded files are saved in Downloads\\GitHubManager.
"""


class BuildMixin(object):

    # ------------------------------------------------------------ login
    def do_login(self, tok):
        s = self.settings
        old = s.token
        s.token = tok

        def done(r):
            if not r.ok or not isinstance(r.data, dict):
                s.token = old
                self.fail(r)
                return
            s.user = r.data.get("login") or ""
            s.repos = None
            s.save()
            self.notify("Logged in as " + s.user)
            self.go_home()
        self.get("/user", done, always=True)

    def scr_login(self):
        ref = {}

        def build(b):
            b.text("To use this add-on you need a GitHub personal access token.\n"
                   "1. Press Open GitHub token page. GitHub opens in your browser with the needed permissions selected.\n"
                   "2. Sign in, choose an expiry, press Generate token and copy the token.\n"
                   "3. Come back here, press Paste and then Login.")
            ref["pw"] = b.field("Personal access token", "", password=True)
            ref["plain"] = b.field("Personal access token (visible)", "")
            ref["plain"].Hide()
            ref["show"] = b.check("Show token", False)

            def toggle(evt=None):
                show = ref["show"].GetValue()
                src, dst = (ref["pw"], ref["plain"]) if show else (ref["plain"], ref["pw"])
                dst.SetValue(src.GetValue())
                src.Hide()
                dst.Show()
                self.content.Layout()
                self.notify("Token visible" if show else "Token hidden")
            ref["show"].Bind(wx.EVT_CHECKBOX, toggle)
            b.text("Only the permissions repo, workflow, delete_repo, read:user, read:org and user:follow are used. "
                   "Your token stays on this computer.")

        def token():
            c = ref["plain"] if ref["show"].GetValue() else ref["pw"]
            return c.GetValue().strip()

        def paste():
            clip = self.paste().strip()
            if not clip:
                self.notify("Clipboard is empty")
                return
            (ref["plain"] if ref["show"].GetValue() else ref["pw"]).SetValue(clip)
            self.notify("Token pasted")

        def login():
            t = token()
            if not t:
                self.notify("Paste your token first")
                return
            self.do_login(t)
        has = bool(self.settings.token)
        self.screen("Login to GitHub", build, footer=[
            ("Open GitHub token page", lambda: self.open_url(G.TOKEN_URL)), ("Paste", paste), ("Login", login)],
            noback=not has)

    # ------------------------------------------------------------ My APKs
    def scr_apks(self):
        def build(b):
            d = G.apk_dir()
            b.text("Folder: " + d)
            files = []
            for n in os.listdir(d):
                p = os.path.join(d, n)
                if os.path.isfile(p) and n.lower().endswith(".apk"):
                    files.append(p)
            files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            b.heading("%d APK files" % len(files))
            if not files:
                b.text("No APK saved yet. Use Build APK on a repository to build and download one automatically.")

            def menu(p):
                i = self.choose(os.path.basename(p), ["Open the folder", "Copy file path", "Delete APK"])
                if i == 0:
                    self.open_path(os.path.dirname(p))
                elif i == 1:
                    self.copy(p, "File path")
                elif i == 2:
                    if self.confirm("Delete APK", "Delete %s from this computer?" % os.path.basename(p)):
                        try:
                            os.remove(p)
                        except OSError as e:
                            self.notify("Cannot delete: %s" % e)
                            return
                        self.notify("APK deleted")
                        self.refresh()
            lb = b.lst("APK files", on_open=menu, on_menu=menu)
            lb.set([("%s, %s" % (os.path.basename(p), G.fmt_size(os.path.getsize(p))), p) for p in files])

        def github_apks():
            self.pick_repo("Open APK folder of repository",
                           lambda full, r: self.go(self.scr_files, full, branch_of(r), "APK", False))
        self.screen("My APKs", build, footer=[("GitHub APKs", github_apks), ("Refresh", self.refresh)])

    # ------------------------------------------------------------ build
    def prompt_build(self, full, branch):
        i = self.choose("Create APK for " + full, [
            "Build Signed Release APK (production)", "Build Debug APK (for testing)", "Build Unsigned Release APK",
            "Signing Key Setup for this repo", "My Signing Key", "View recent builds and logs"])
        if i == 0:
            self.start_signed(full, branch)
        elif i == 1:
            self.start_build(full, branch, "debug")
        elif i == 2:
            self.start_build(full, branch, "release")
        elif i == 3:
            self.go(self.scr_signing, full, branch)
        elif i == 4:
            self.go(self.scr_key_profile, None)
        elif i == 5:
            self.go(self.scr_actions, full, branch)

    def start_build(self, full, branch, mode):
        def work(job):
            return G.auto_build(self.gh, self.settings, full, branch, mode, job.say, job.is_stopped)

        def done(res):
            kind, payload = res
            if kind == "apks":
                self.notify("APK downloaded to " + G.apk_dir())
                self.go(self.scr_apks)
            elif kind == "log":
                self.go(self.scr_text, "Build failed", payload)
            elif kind == "error":
                self.notify(payload)
                if payload.startswith("Build finished, but no APK"):
                    self.go(self.scr_files, full, branch, "APK", False)
        self.run(work, done, "Setting repository permissions", always=True)

    # ------------------------------------------------------------ signing
    def start_signed(self, full, branch):
        def after_key():
            def work(job):
                return G.configure_signing(self.gh, self.settings, full, job.say)

            def done(res):
                ok, msg = res
                self.notify(msg)
                if ok:
                    self.start_build(full, branch, "signed_release")
            self.run(work, done, "Checking signing setup", always=True)
        self.ensure_key(after_key)

    def key_valid(self):
        s = self.settings
        if not s.has_key():
            return False
        r = G.check_keystore(s.key_path, s.key_pass, s.key_alias)
        return r is not False

    def ensure_key(self, cb):
        s = self.settings
        if s.has_key():
            if self.key_valid():
                cb()
                return
            if self.confirm("Saved key does not open",
                            "The saved alias or password does not match the key file, so signing would fail. "
                            "Create a new key automatically? The old file stays in the Keystore folder as a backup."):
                self.create_key_auto(cb)
            return
        if G.find_keytool():
            i = self.choose("You have no signing key yet",
                            ["Create a key automatically (recommended)", "Use an existing key file (.p12 or .jks)"])
            if i == 0:
                self.create_key_auto(cb)
            elif i == 1:
                self.import_existing_key(cb)
        else:
            self.info("Signing key",
                      "Java keytool was not found, so a key cannot be created here. Pick an existing key file "
                      "(for example the one the phone app made). Installing Java (JDK) lets the add-on create keys itself.")
            self.import_existing_key(cb)

    def create_key_auto(self, cb, alias="release", pw=None):
        s = self.settings
        pw = pw or G.rand_pass(14)
        dest = os.path.join(G.key_dir(), "release_%s.p12" % time.strftime("%Y%m%d_%H%M%S"))

        def work(job):
            return G.make_keystore(dest, alias, pw, s.user or "Developer")

        def done(res):
            ok, msg = res
            if not ok:
                self.notify("Key creation failed: " + str(msg))
                return
            s.key_path, s.key_alias, s.key_pass = dest, alias, pw
            s.key_ver = str(int(time.time()))
            s.save()
            details = "Alias: %s\nPassword: %s\nFile: %s\n\nThe key is saved on this computer and used for all your " \
                      "repositories. Keep a backup of the file and this password. Apps signed with this key can only " \
                      "be updated by the same key." % (alias, pw, dest)
            self.copy(details, "Key details")
            self.info("Signing key created", details + "\n\n(The details were also copied to the clipboard.)")
            cb()
        self.run(work, done, "Creating your signing key. This takes a few seconds", always=True)

    def import_existing_key(self, on_done):
        s = self.settings
        wildcard = ("Keystore files|*.p12;*.pfx;*.jks;*.keystore|All files|*.*")
        paths = self.pick_files("Choose the keystore file", wildcard)
        if not paths:
            return
        path = paths[0]
        pw = self.ask("Password of " + os.path.basename(path), "Keystore password", "", password=True)
        if not pw:
            self.notify("Password is required")
            return
        alias = self.ask("Key alias", "Alias (example: release)", s.key_alias or "release")
        if not alias or not alias.strip():
            self.notify("Alias is required")
            return
        alias = alias.strip()
        if G.check_keystore(path, pw.strip(), alias) is False:
            self.notify("Cannot open this keystore. Wrong password, alias or unsupported file.")
            return
        s.key_path, s.key_alias, s.key_pass = path, alias, pw.strip()
        s.key_ver = str(int(time.time()))
        s.save()
        self.notify("Signing key saved: " + os.path.basename(path))
        self.key_changed(on_done)

    def key_changed(self, on_done):
        if on_done:
            if len(self.nav) > 1 and self.nav[-1][0] == self.scr_key_profile:
                self.nav.pop()
            on_done()
        else:
            self.replace(self.scr_key_profile, None)

    def create_key_custom(self, on_done):
        s = self.settings
        if s.has_key() and not self.confirm(
                "Create a new key?", "Apps already installed with the old key cannot be updated by apps signed with "
                                      "a new key. The old file stays in the Keystore folder. Continue?"):
            return
        alias = self.ask("Key alias", "Alias (example: release)", s.key_alias or "release")
        if alias is None:
            return
        alias = "".join(ch for ch in alias if ch.isalnum() or ch in "._-")
        if not alias:
            self.notify("Alias is required")
            return
        pw = self.ask("Choose your password", "At least 6 characters", "", password=True)
        if pw is None:
            return
        if len(pw.strip()) < 6:
            self.notify("Password must be at least 6 characters")
            return
        self.create_key_auto(lambda: self.key_changed(on_done), alias, pw.strip())

    def change_key_password(self, on_done):
        s = self.settings
        if not s.has_key():
            self.notify("Create or pick a key first")
            return
        p1 = self.ask("New password", "At least 6 characters", "", password=True)
        if p1 is None:
            return
        p1 = p1.strip()
        if len(p1) < 6:
            self.notify("Password must be at least 6 characters")
            return
        p2 = self.ask("Type the new password again", "Confirm password", "", password=True)
        if p2 is None or p2.strip() != p1:
            self.notify("Passwords do not match. Nothing changed.")
            return
        backup = os.path.join(G.key_dir(), "backup_%s.p12" % time.strftime("%Y%m%d_%H%M%S"))
        try:
            import shutil
            shutil.copy2(s.key_path, backup)
        except Exception:
            pass

        def work(job):
            return G.change_key_password(s.key_path, s.key_alias, s.key_pass, p1)

        def done(res):
            ok, msg = res
            if not ok:
                self.notify("Could not change password: " + msg)
                return
            s.key_pass = p1
            s.key_ver = str(int(time.time()))
            s.save()
            self.notify("Password changed. Use Auto Setup or Build on any repository to update it there.")
            self.key_changed(on_done)
        self.run(work, done, "Changing password", always=True)

    def scr_key_profile(self, on_done):
        s = self.settings

        def build(b):
            if s.has_key():
                b.heading("Signing key is ready")
                b.text("Alias: %s\nFile: %s" % (s.key_alias, s.key_path))
                b.text("This key is used automatically for every repository.")
            else:
                b.heading("No signing key yet")
                b.text("Press Create Key below. The alias, password and certificate are made automatically "
                       "(needs Java keytool), or use an existing key file.")
            b.heading("More options")
            if s.has_key():
                b.button("Show alias and password", lambda: self.info(
                    "Signing key details", "Alias: %s\nPassword: %s\nFile: %s" % (s.key_alias, s.key_pass, s.key_path)))
                b.button("Copy alias and password", lambda: self.copy(
                    "Alias: %s\nPassword: %s\nFile: %s" % (s.key_alias, s.key_pass, s.key_path), "Key details"))
                b.button("Open the key file folder", lambda: self.open_path(os.path.dirname(s.key_path)))
            b.button("Create key with my own alias and password", lambda: self.create_key_custom(on_done))
            if s.has_key():
                b.button("Change key password", lambda: self.change_key_password(on_done))
            b.button("Use an existing key file (.p12 or .jks)", lambda: self.import_existing_key(on_done))
            b.text("Keystore folder: " + G.key_dir())

        def make():
            if s.has_key() and not self.confirm(
                    "Create a new key?", "Apps already installed with the old key cannot be updated by apps signed "
                                          "with a new key. The old key file stays in the Keystore folder. Continue?"):
                return
            if not G.find_keytool():
                self.notify("Java keytool was not found. Use an existing key file or install Java.")
                return
            self.create_key_auto(lambda: self.key_changed(on_done))
        self.screen("My Signing Key", build, footer=[("New Key" if s.has_key() else "Create Key", make)])

    def scr_signing(self, full, branch):
        s = self.settings

        def build(b):
            b.text(("Your key: %s (%s)" % (s.key_alias, os.path.basename(s.key_path))) if s.has_key()
                   else "No signing key yet. Press Auto Setup and the key is created for you.")
            head = b.heading("Checking repository signing setup")
            box = b.text("", name="Signing status")

            def work(job):
                secrets_set, vars_set, read_ok = set(), set(), False
                rs = self.gh.req("GET", "/repos/%s/actions/secrets?per_page=100" % full)
                if rs.ok and isinstance(rs.data, dict):
                    read_ok = True
                    secrets_set = set(x.get("name") for x in rs.data.get("secrets") or [])
                rv = self.gh.req("GET", "/repos/%s/actions/variables?per_page=100" % full)
                if rv.ok and isinstance(rv.data, dict):
                    read_ok = True
                    vars_set = set(x.get("name") for x in rv.data.get("variables") or [])
                return read_ok, secrets_set, vars_set, rs

            def done(res):
                read_ok, secrets_set, vars_set, rs = res
                missing = [n for n in G.SIGN_SECRETS if n not in secrets_set and n not in vars_set]
                fresh = bool(s.key_ver) and s.synced.get(full) == s.key_ver
                if not read_ok:
                    self.settext(head, "Setup status unavailable")
                    self.settext(box, "Could not read status: " + G.err_text(rs))
                    return
                if not missing and fresh:
                    self.settext(head, "Ready: signing is configured")
                elif not missing:
                    self.settext(head, "Configured, but the key changed. Press Auto Setup to update")
                else:
                    self.settext(head, "Not configured yet. Press Auto Setup")
                self.settext(box, "\n".join("%s: %s" % (n, "Secret" if n in secrets_set else ("Saved" if n in vars_set else "Missing"))
                                            for n in G.SIGN_SECRETS))
            self.run(work, done, "Please wait")

        def auto_setup():
            def after_key():
                def w(job):
                    return G.configure_signing(self.gh, s, full, job.say)

                def d(res):
                    self.notify(res[1])
                    self.refresh()
                self.run(w, d, "Checking signing setup", always=True)
            self.ensure_key(after_key)
        self.screen("Signing Key: " + full, build, footer=[
            ("Auto Setup", auto_setup), ("Build", lambda: self.start_signed(full, branch)),
            ("My Key", lambda: self.go(self.scr_key_profile, lambda: self.replace(self.scr_signing, full, branch)))])

    # ------------------------------------------------------------ build actions
    def scr_actions(self, full, branch):
        def build(b):
            head = b.heading("Recent builds")
            lb = b.lst("Recent builds", on_open=lambda r: run_menu(r), on_menu=lambda r: run_menu(r))

            def run_menu(r):
                done = r.get("status") == "completed"
                st = (r.get("conclusion") or "completed") if done else (r.get("status") or "running")
                rid, url = r.get("id"), r.get("html_url")
                if done:
                    opts = ["View build log", "Re-run this build", "Open APK folder", "Open in browser"]
                else:
                    opts = ["Refresh status", "Cancel this build", "Open in browser"]
                k = self.choose("%s (%s)" % (r.get("name") or "Build", st), opts)
                if k is None:
                    return
                if not done:
                    if k == 0:
                        self.refresh()
                    elif k == 1:
                        def cancelled(x):
                            if not x.ok:
                                self.fail(x)
                                return
                            self.notify("Cancel requested")
                            self.refresh()
                        self.load("POST", "/repos/%s/actions/runs/%s/cancel" % (full, rid), {}, cancelled, always=True)
                    elif url:
                        self.open_url(url)
                else:
                    if k == 0:
                        def got(res):
                            text, err = G.run_log(self.gh, full, rid)
                            return text, err

                        def shown(res):
                            if res[0] is None:
                                self.notify(res[1])
                                return
                            self.go(self.scr_text, "Build log", res[0])
                        self.run(got, shown, "Loading build log", always=True)
                    elif k == 1:
                        def rerun(x):
                            if not x.ok:
                                self.fail(x)
                                return
                            self.notify("Re-run started")
                            self.refresh()
                        self.load("POST", "/repos/%s/actions/runs/%s/rerun" % (full, rid), {}, rerun, always=True)
                    elif k == 2:
                        self.go(self.scr_files, full, r.get("head_branch") or branch, "APK", False)
                    elif url:
                        self.open_url(url)

            def done_runs(r):
                d = r.data if r.ok and isinstance(r.data, dict) else None
                if d is None or not isinstance(d.get("workflow_runs"), list):
                    self.fail(r)
                    return
                runs = d["workflow_runs"]
                self.settext(head, "%d recent builds" % len(runs))
                if not runs:
                    self.notify("No workflow runs yet. Press Build to start one.")
                rows = []
                for x in runs:
                    st = (x.get("conclusion") or "completed") if x.get("status") == "completed" else (x.get("status") or "running")
                    rows.append(("%s, %s, branch %s, %s" % (x.get("name") or "Workflow", st,
                                                            x.get("head_branch") or branch, G.short(x.get("created_at"))), x))
                lb.set(rows)
            self.get("/repos/%s/actions/runs?per_page=15" % full, done_runs)
        self.screen("Actions: " + full, build, footer=[
            ("Build", lambda: self.prompt_build(full, branch)), ("Refresh", self.refresh),
            ("APKs", lambda: self.go(self.scr_files, full, branch, "APK", False))])

    # ------------------------------------------------------------ token check, about, settings
    def scr_token_info(self):
        out = {"text": ""}

        def build(b):
            box = b.block("Checking token, please wait...", name="Token check", height=200)

            def work(job):
                return self.gh.req("GET", "/user"), self.gh.req("GET", "/rate_limit")

            def done(res):
                r, rl = res
                lines = ["Token:", self.settings.token or "No token saved", ""]
                if r.ok and isinstance(r.data, dict):
                    lines += ["Status: VALID", "Account: " + str(r.data.get("login"))]
                    if r.data.get("name"):
                        lines.append("Name: " + str(r.data["name"]))
                    lines.append("Account type: " + str(r.data.get("type") or ""))
                else:
                    lines += ["Status: NOT VALID", G.err_text(r)]
                rate = (rl.data or {}).get("rate") if rl.ok and isinstance(rl.data, dict) else None
                if rate:
                    lines += ["", "API calls left: %s of %s" % (rate.get("remaining"), rate.get("limit"))]
                out["text"] = "\n".join(lines)
                self.settext(box, out["text"])
                self.notify("Token check finished")
            self.run(work, done, "Please wait")
        self.screen("Token Check", build, footer=[
            ("Copy Token", lambda: self.copy(self.settings.token, "Token") if self.settings.token else self.notify("No token saved")),
            ("Copy All", lambda: self.copy(out["text"], "Token details")), ("Refresh", self.refresh)])

    def scr_about(self):
        def build(b):
            b.heading("GitHub Manager for NVDA")
            b.text("Created by syed wajeeh ul hassan naqvi")
            b.text("Developer contact (WhatsApp / phone): +923116674054")
            b.heading("User Guide")
            b.block(USER_GUIDE, name="User Guide")
        self.screen("About", build, footer=[
            ("Contact Developer (WhatsApp)", lambda: self.open_url("https://wa.me/923116674054")),
            ("Copy Guide", lambda: self.copy(USER_GUIDE, "User Guide"))])

    def scr_settings(self):
        s = self.settings

        def build(b):
            b.heading("Account and Storage")
            b.text("Logged in as: " + str(s.user))
            b.text("Signing Key: " + (("Ready (%s)" % s.key_alias) if s.has_key() else
                                      "Not created yet. It is created or picked on the first signed build."))
            b.text("Download folder: " + G.download_dir())
            b.button("My Signing Key", lambda: self.go(self.scr_key_profile, None))
            b.button("Open the download folder", lambda: self.open_path(G.download_dir()))
            b.button("Check token and view it", lambda: self.go(self.scr_token_info))
            b.button("Open the GitHub token page in the browser", lambda: self.open_url(G.TOKEN_URL))

        def rate():
            def done(r):
                rt = (r.data or {}).get("rate") if r.ok and isinstance(r.data, dict) else None
                if not rt:
                    self.fail(r)
                    return
                self.notify("GitHub API remaining: %s of %s" % (rt.get("remaining"), rt.get("limit")))
            self.get("/rate_limit", done, always=True)

        def logout():
            if self.confirm("Log out", "Remove the saved token from this computer?"):
                s.token, s.user, s.repos, s.sres, s.sq = "", "", None, [], ""
                s.save()
                self.nav = []
                self.go(self.scr_login)
        self.screen("Settings", build, footer=[
            ("Rate", rate), ("Token", lambda: self.go(self.scr_login)), ("Logout", logout),
            ("About", lambda: self.go(self.scr_about))])
