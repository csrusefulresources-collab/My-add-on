# -*- coding: UTF-8 -*-
"""Search GitHub, other people's repositories, follow, downloads and the source code viewer."""
import os

from . import ghapi as G
from .scr_repo import branch_of


class ExploreMixin(object):

    def download_menu(self, full, name, url, accept):
        isapk = name.lower().endswith(".apk")
        dest = os.path.join(G.apk_dir(), G.safe_name(full) + "_" + G.safe_name(name)) if isapk else \
            os.path.join(G.download_dir(), G.safe_name(full), G.safe_name(name))
        i = self.choose(name, ["Download to computer", "Download and open the folder"])
        if i is None:
            return

        def done(r):
            if not r.ok:
                if not (r.code == 0 and r.text == "Stopped"):
                    self.fail(r)
                return
            self.notify("Saved to " + dest)
            if i == 1:
                self.open_path(os.path.dirname(dest))
        self.run(lambda job: G.download_file(self.gh, url, dest, accept, job.say, job.is_stopped),
                 done, "Downloading file", always=True)

    # ------------------------------------------------------------ follow
    def set_follow(self, login, on, cb):
        def done(r):
            if not r.ok:
                if r.code in (403, 404):
                    self.notify("GitHub refused (%d). The token needs the user:follow permission. Log out and login again with a new token." % r.code)
                else:
                    self.fail(r)
                return
            cb()
        self.load("PUT" if on else "DELETE", "/user/following/" + G.urlenc(login), None, done, always=True)

    # ------------------------------------------------------------ search
    def scr_search(self):
        s = self.settings

        def build(b):
            ref = {}

            def add_rows(items, kind):
                rows = []
                for it in items:
                    if kind == "users":
                        rows.append(("%s, %s" % (it.get("login"), it.get("type") or "User"), it))
                    else:
                        line = "%s, %s stars" % (it.get("full_name"), it.get("stargazers_count", 0))
                        if it.get("language"):
                            line += ", " + str(it["language"])
                        if it.get("description"):
                            line += ": " + str(it["description"])[:90]
                        rows.append((line, it))
                return rows

            def show():
                ref["lb"].set(add_rows(s.sres, s.skind))
                self.settext(ref["head"], "%d of %d %s" % (len(s.sres), s.stotal,
                                                           "people" if s.skind == "users" else "repositories"))
                ref["more"].Enable(bool(s.shas))

            def run_search(kind, page):
                q = ref["fq"].GetValue().strip() if page == 1 else s.sq
                if not q:
                    self.notify("Type what you want to find first")
                    return
                url = ("/search/users?q=" if kind == "users" else "/search/repositories?q=") + G.urlenc(q) + \
                    "&per_page=30&page=%d" % page

                def done(r):
                    d = r.data if r.ok and isinstance(r.data, dict) else None
                    if d is None:
                        self.fail(r)
                        return
                    if page == 1:
                        s.sres = []
                    s.sq, s.skind, s.spage, s.stotal = q, kind, page, d.get("total_count", 0)
                    items = d.get("items") or []
                    s.sres.extend(items)
                    s.shas = len(items) >= 30 and len(s.sres) < 300 and len(s.sres) < s.stotal
                    show()
                    if not s.sres:
                        self.notify("Nothing found. Try other words.")
                    else:
                        self.notify("%d results shown" % len(s.sres))
                self.get(url, done, "Searching")

            def opened(it):
                if s.skind == "users":
                    self.go(self.scr_person, it["login"])
                else:
                    self.go(self.scr_repo, it["full_name"], branch_of(it), it)

            ref["fq"] = b.field("What do you want to find? (name, topic, app, tool)", s.sq,
                                enter=lambda: run_search("repos", 1))
            b.row([("Search repositories", lambda: run_search("repos", 1)),
                   ("Search people", lambda: run_search("users", 1))])
            b.text("Open a repository to download its APK, EXE and files or read its source code. "
                   "Open a person to follow or unfollow them and see everything they uploaded.")
            ref["head"] = b.heading("Results")
            ref["lb"] = b.lst("Results", on_open=opened)
            ref["more"] = b.button("Load more results", lambda: run_search(s.skind, s.spage + 1))
            if s.sres:
                show()
            else:
                ref["more"].Enable(False)
        self.screen("Search GitHub", build)

    # ------------------------------------------------------------ repository of any person
    def scr_repo(self, full, branch, r):
        def build(b):
            if r and r.get("description"):
                b.text(str(r["description"]))
            if r:
                b.text("%s stars, %s forks%s, updated %s" % (
                    r.get("stargazers_count", 0), r.get("forks_count", 0),
                    (", " + str(r["language"])) if r.get("language") else "",
                    G.short(r.get("pushed_at") or r.get("updated_at"))))
            b.button("Downloads (APK, EXE, NVDA add-on, ZIP, releases)", lambda: self.go(self.scr_downloads, full, branch))
            b.button("Source code (read and copy)", lambda: self.go(self.scr_source, full, branch))
            b.button("Browse all files", lambda: self.go(self.scr_files, full, branch, "", True))
            b.button("Download complete source code (ZIP)", lambda: self.source_zip(full, branch, False))
            b.button("Download source code with libraries (submodules)", lambda: self.source_zip(full, branch, True))
            owner = G.owner_of(full)
            b.button("Owner: %s (profile, follow)" % owner, lambda: self.go(self.scr_person, owner))
            b.button("Open on GitHub in the browser", lambda: self.open_url("https://github.com/" + full))
        self.screen(full, build)

    # ------------------------------------------------------------ downloads of a repository
    def scr_downloads(self, full, branch):
        def build(b):
            b.text("Find and download APK, EXE, NVDA add-on, ZIP and other files of this repository. "
                   "Open a file, then choose Download. Files are saved in Downloads, GitHubManager.")
            mode = {"v": "all"}
            rels, files = [], []
            msgs = {"rel": None, "file": None}
            ref = {}

            def matches(name):
                q = ref["fq"].GetValue().strip().lower()
                if q and q not in name.lower():
                    return False
                if mode["v"] == "all":
                    return True
                e = G.ext_of(name)
                return e is not None and e in G.FILTER_EXTS[mode["v"]]

            def render():
                rows, shown = [], 0
                filtering = mode["v"] != "all" or bool(ref["fq"].GetValue().strip())
                if msgs["rel"]:
                    self.settext(ref["rhead"], "Releases: " + msgs["rel"])
                for rel in rels:
                    tag = rel.get("tag_name") or ""
                    nm = rel.get("name") or tag
                    for a in rel.get("assets") or []:
                        if matches(a.get("name") or ""):
                            shown += 1
                            rows.append(("%s, release %s, %s, %s downloads" % (
                                a.get("name"), nm, G.fmt_size(a.get("size")), a.get("download_count", 0)),
                                {"full": full, "name": a.get("name"), "url": a.get("url"), "accept": "application/octet-stream"}))
                    if not filtering and rel.get("zipball_url"):
                        rows.append(("Source code ZIP of " + tag,
                                     {"full": full, "name": G.safe_name(tag) + "_source.zip", "url": rel["zipball_url"], "accept": None}))
                ref["rlb"].set(rows)
                if not msgs["rel"]:
                    self.settext(ref["rhead"], "Releases, %d files" % shown)
                frows, total = [], 0
                for it in files:
                    if matches(it["path"]):
                        total += 1
                        if len(frows) < 300:
                            p = it["path"]
                            frows.append(("%s, %s" % (p, G.fmt_size(it.get("size"))),
                                          {"full": full, "name": p.split("/")[-1],
                                           "url": G.API + "/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(p), G.urlenc(branch)),
                                           "accept": "application/vnd.github.raw"}))
                ref["flb"].set(frows)
                self.settext(ref["fhead"], msgs["file"] or "Files inside the repository, %d" % total)
                self.notify("%d files found" % (shown + total))

            def setmode(m, label):
                mode["v"] = m
                render()
                self.notify(label + " filter")

            ref["fq"] = b.field("Filter by file name (optional)", enter=render)
            b.row([("All", lambda: setmode("all", "All files")), ("APK", lambda: setmode("apk", "APK")),
                   ("EXE", lambda: setmode("exe", "EXE"))])
            b.row([("NVDA add-on", lambda: setmode("nvda", "NVDA add-on")), ("ZIP", lambda: setmode("zip", "ZIP")),
                   ("Filter", render)])
            ref["rhead"] = b.heading("Releases")
            open_item = lambda d: self.download_menu(d["full"], d["name"], d["url"], d["accept"])
            ref["rlb"] = b.lst("Release files", on_open=open_item, height=200)
            ref["fhead"] = b.heading("Files inside the repository")
            ref["flb"] = b.lst("Repository files", on_open=open_item, height=260)

            def got_tree(r):
                d = r.data if r.ok and isinstance(r.data, dict) else None
                if d is None or not isinstance(d.get("tree"), list):
                    msgs["file"] = "This repository has no files." if r.code in (404, 409) else G.err_text(r)
                else:
                    for it in d["tree"]:
                        if it.get("type") == "blob" and G.is_download_file(it["path"]):
                            files.append(it)
                render()

            def got_rel(r):
                if not r.ok or not isinstance(r.data, list):
                    msgs["rel"] = G.err_text(r)
                else:
                    rels.extend(r.data)
                self.get("/repos/%s/git/trees/%s?recursive=1" % (full, G.urlenc(branch)), got_tree)
            self.get("/repos/%s/releases?per_page=30" % full, got_rel)
        self.screen("Downloads: " + full, build)

    # ------------------------------------------------------------ source code viewer
    def scr_source(self, full, branch):
        def build(b):
            b.text("Open a file to read its code. On the next screen use Copy All.")
            files = []
            ref = {}

            def render():
                q = ref["fq"].GetValue().strip().lower()
                rows = []
                total = 0
                for it in files:
                    p = it["path"]
                    if q and q not in p.lower():
                        continue
                    total += 1
                    if len(rows) < 300:
                        rows.append(("%s, %s" % (p, G.fmt_size(it.get("size"))), it))
                ref["lb"].set(rows)
                self.settext(ref["head"], "%d files%s" % (total, ", first %d shown, use the filter" % len(rows) if total > len(rows) else ""))
                self.notify("%d files shown" % total)

            def opened(it):
                if (it.get("size") or 0) > 1000000:
                    self.notify("This file is larger than 1 MB. Use Download instead.")
                else:
                    self.view_source(full, branch, it["path"])

            ref["fq"] = b.field("Filter by file name (optional)", enter=render)
            b.row([("Filter", render), ("Clear", lambda: (ref["fq"].SetValue(""), render()))])
            ref["head"] = b.heading("Files")
            ref["lb"] = b.lst("Source files", on_open=opened)

            def done(r):
                d = r.data if r.ok and isinstance(r.data, dict) else None
                if d is None or not isinstance(d.get("tree"), list):
                    self.notify("This repository has no files." if r.code in (404, 409) else G.err_text(r))
                    return
                for it in d["tree"]:
                    if it.get("type") == "blob" and G.is_text_file(it["path"]):
                        files.append(it)
                render()
            self.get("/repos/%s/git/trees/%s?recursive=1" % (full, G.urlenc(branch)), done)
        self.screen("Source code: " + full, build)

    # ------------------------------------------------------------ a person
    def scr_person(self, login):
        def build(b):
            info = b.text("Loading profile...", name="Profile")
            state = {"following": None}
            fb = b.button("Checking follow status...", lambda: toggle())

            def toggle():
                if login == self.settings.user:
                    self.notify("This is your own account")
                    return
                if state["following"] is None:
                    self.notify("Please wait, checking follow status")
                    return
                want = not state["following"]

                def changed():
                    state["following"] = want
                    fb.SetLabel(("Unfollow " if want else "Follow ") + login)
                    self.notify(("You now follow " if want else "You unfollowed ") + login)
                self.set_follow(login, want, changed)

            if login == self.settings.user:
                fb.SetLabel("This is your own account")
            else:
                def got_follow(r):
                    state["following"] = bool(r.ok)
                    fb.SetLabel(("Unfollow " if r.ok else "Follow ") + login)
                self.get("/user/following/" + G.urlenc(login), got_follow)
            b.button("Latest downloads (APK, EXE, NVDA add-on, ZIP) by " + login, lambda: self.person_downloads(login))
            b.button("Open profile in the browser", lambda: self.open_url("https://github.com/" + login))
            b.heading("Repositories")
            lb = b.lst("Repositories", on_open=lambda r: self.go(self.scr_repo, r["full_name"], branch_of(r), r))

            def got_profile(r):
                d = r.data if r.ok and isinstance(r.data, dict) else None
                if d is None:
                    self.settext(info, login)
                    return
                parts = [d.get("name") or login]
                if d.get("bio"):
                    parts.append(str(d["bio"]))
                parts.append("%s followers, following %s, %s public repositories" % (
                    d.get("followers", 0), d.get("following", 0), d.get("public_repos", 0)))
                self.settext(info, "\n".join(parts))
            self.get("/users/" + G.urlenc(login), got_profile)

            def work(job):
                return self.gh.fetch_all("/users/%s/repos?sort=pushed" % G.urlenc(login), 5)

            def got_repos(res):
                lst, resp = res
                if lst is None:
                    self.fail(resp)
                    return
                if not lst:
                    self.notify("No public repositories.")
                lb.set([(G.repo_line(r), r) for r in lst])
                self.notify("%d repositories loaded" % len(lst))
            self.run(work, got_repos, "Loading repositories")
        self.screen(login, build)

    def person_downloads(self, login):
        def work(job):
            return G.person_downloads(self.gh, login, job.say, job.is_stopped)

        def done(res):
            data, err = res
            if data is None:
                self.notify(err)
                return
            items, total = data
            self.go(self.scr_person_dl, login, items, total)
        self.run(work, done, "Looking for uploads by " + login, always=True)

    def scr_person_dl(self, login, items, total):
        def build(b):
            b.text("Found %d downloadable files in the latest %d repositories (of %d). Open a file to download it." % (
                len(items), min(total, 20), total))
            if not items:
                b.text("No APK, EXE, NVDA add-on, ZIP files or releases found. Open a repository to look deeper.")
            lb = b.lst("Downloadable files", on_open=lambda it: self.download_menu(it["full"], it["name"], it["url"], it["accept"]))
            lb.set([("%s, %s, %s, %s" % (it["name"], it["full"], it["info"], G.fmt_size(it.get("size"))), it) for it in items])
        self.screen("Downloads: " + login, build)

    # ------------------------------------------------------------ people I follow
    def scr_following(self):
        def build(b):
            b.button("Find people to follow (search)", lambda: (setattr(self.settings, "skind", "users"), self.go(self.scr_search)))
            b.text("Open a person to see their repositories, unfollow them and download what they uploaded.")
            head = b.heading("People you follow")
            lb = b.lst("People you follow", on_open=lambda u: self.go(self.scr_person, u["login"]))

            def work(job):
                return self.gh.fetch_all("/user/following", 10)

            def done(res):
                lst, resp = res
                if lst is None:
                    self.fail(resp)
                    return
                self.settext(head, "%d people you follow" % len(lst))
                if not lst:
                    self.notify("You do not follow anyone yet. Use search to find people.")
                lb.set([(u["login"], u) for u in lst])
            self.run(work, done, "Loading")
        self.screen("Following", build)
