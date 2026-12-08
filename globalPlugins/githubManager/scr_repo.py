# -*- coding: UTF-8 -*-
"""Home (repository list), repository management, files, upload, commits, releases, branches, permissions."""
import os
import base64

from . import ghapi as G


def branch_of(r):
    return (r or {}).get("default_branch") or "main"


class RepoMixin(object):

    # ------------------------------------------------------------ repository list
    def load_repos(self, cb):
        def work(job):
            return self.gh.fetch_all("/user/repos?sort=pushed", 10)

        def done(res):
            lst, resp = res
            if lst is None:
                self.fail(resp)
                return
            self.settings.repos = lst
            cb()
        self.run(work, done, "Loading repositories")

    def with_repos(self, cb):
        if self.settings.repos is not None:
            cb()
        else:
            self.load_repos(cb)

    def pick_repo(self, title, cb):
        def go_pick():
            repos = self.settings.repos or []
            if not repos:
                self.notify("You have no repositories yet. Create one first.")
                return
            i = self.choose(title, [r["full_name"] for r in repos])
            if i is not None:
                cb(repos[i]["full_name"], repos[i])
        self.with_repos(go_pick)

    def scr_home(self):
        s = self.settings

        def build(b):
            ref = {}

            def render():
                q = ref["fq"].GetValue().strip().lower()
                s.q = q
                lst = [r for r in (s.repos or [])
                       if not q or q in r["full_name"].lower() or q in (r.get("description") or "").lower()]
                if s.sort == "name":
                    lst.sort(key=lambda r: r["full_name"].lower())
                else:
                    lst.sort(key=lambda r: str(r.get("pushed_at") or r.get("updated_at") or ""), reverse=True)
                lst.sort(key=lambda r: 0 if s.is_pinned(r["full_name"]) else 1)
                ref["lb"].set([(G.repo_line(r, s.is_pinned(r["full_name"])), r) for r in lst])
                self.settext(ref["counter"], "%d repositories, %s" % (
                    len(lst), "sorted by name" if s.sort == "name" else "sorted by recent"))
                self.notify("%d repositories shown" % len(lst))

            def do_sort():
                s.sort = "pushed" if s.sort == "name" else "name"
                s.save()
                render()

            def do_refresh():
                s.repos = None
                self.load_repos(render)

            ref["fq"] = b.field("Search repositories", s.q, enter=render)
            b.row([("Search GitHub", lambda: self.go(self.scr_search)),
                   ("Following", lambda: self.go(self.scr_following))])
            b.row([("Search", render),
                   ("Clear", lambda: (ref["fq"].SetValue(""), render())),
                   ("Sort", do_sort),
                   ("Refresh", do_refresh)])
            ref["counter"] = b.heading("Repositories")
            ref["lb"] = b.lst("Repositories",
                              on_open=lambda r: self.go(self.scr_files, r["full_name"], branch_of(r), "", False),
                              on_menu=lambda r: self.repo_menu(r, render))
            self.with_repos(render)

        self.screen("GitHub Manager", build, footer=[
            ("New Repo", lambda: self.go(self.scr_new_repo)),
            ("Build APK", lambda: self.pick_repo("Select repository to build APK",
                                                 lambda full, r: self.prompt_build(full, branch_of(r)))),
            ("APKs", lambda: self.go(self.scr_apks)),
            ("Settings", lambda: self.go(self.scr_settings)),
            ("Close", self.close_window),
        ], noback=True)

    # ------------------------------------------------------------ repository menu
    def repo_menu(self, r, on_refresh=None):
        full, branch = r["full_name"], branch_of(r)
        pin = "Unpin from top" if self.settings.is_pinned(full) else "Pin to top"
        opts = ["Open files", pin, "Build APK (Signed or Debug)", "Signing Key Setup for this repo",
                "Commits history", "Releases", "Branches", "Permissions and sharing",
                "Share quickly with username (Write)", "Edit name, description, visibility",
                "Copy repository URL", "Download repository ZIP", "Download source with libraries (submodules)",
                "Open on GitHub website", "Delete repository"]
        i = self.choose(full, opts)
        if i is None:
            return
        if i == 0:
            self.go(self.scr_files, full, branch, "", False)
        elif i == 1:
            self.settings.toggle_pin(full)
            self.notify("Pinned to top" if self.settings.is_pinned(full) else "Unpinned")
            if on_refresh:
                on_refresh()
        elif i == 2:
            self.prompt_build(full, branch)
        elif i == 3:
            self.go(self.scr_signing, full, branch)
        elif i == 4:
            self.go(self.scr_commits, full, branch)
        elif i == 5:
            self.go(self.scr_releases, full, branch)
        elif i == 6:
            self.go(self.scr_branches, full, branch)
        elif i == 7:
            self.go(self.scr_collabs, full)
        elif i == 8:
            self.add_collab(full, None, True)
        elif i == 9:
            self.go(self.scr_edit_repo, r)
        elif i == 10:
            self.copy("https://github.com/" + full, "Repository URL")
        elif i == 11:
            self.source_zip(full, branch, False)
        elif i == 12:
            self.source_zip(full, branch, True)
        elif i == 13:
            self.open_url("https://github.com/" + full)
        else:
            self.delete_repo(r)

    def delete_repo(self, r):
        """Deletes at once. No name typing; one simple Yes/No question only."""
        full = r["full_name"]
        if not self.confirm("Delete repository", "Permanently delete %s and all its files?" % full):
            return

        def done(resp):
            if not resp.ok:
                self.fail(resp)
                return
            self.settings.repos = None
            self.notify("Repository deleted: " + full)
            self.go_home()
        self.load("DELETE", "/repos/" + full, None, done, always=True)

    # ------------------------------------------------------------ sharing
    def add_collab(self, full, after, auto):
        u = self.ask("Share with GitHub username", "Exact GitHub username, not email")
        if u is None:
            return
        user = u.strip()
        for pre in ("https://github.com/", "http://github.com/", "github.com/", "@"):
            if user.startswith(pre):
                user = user[len(pre):]
        user = user.split("/")[0].split("?")[0].split("#")[0].strip()
        if not user:
            return
        if self.settings.user and user.lower() == self.settings.user.lower():
            self.notify("This is your own account. Enter another user's GitHub username.")
            return

        def got(ru):
            if not ru.ok:
                if ru.code == 404:
                    self.notify("No GitHub user named %s. Check the exact username." % user)
                else:
                    self.fail(ru)
                return
            login = (ru.data or {}).get("login") or user
            if auto:
                self.grant(full, login, "push", after)
            else:
                perms = ["pull", "triage", "push", "maintain", "admin"]
                i = self.choose("Permission for " + login, ["Read only", "Triage", "Write (upload and edit)",
                                                            "Maintain", "Admin (full control)"])
                if i is not None:
                    self.grant(full, login, perms[i], after)
        self.get("/users/" + G.urlenc(user), got)

    def grant(self, full, user, perm, after):
        def done(r):
            if not r.ok:
                if r.code in (403, 404):
                    self.notify("GitHub refused permission (%d). Only repository owners or admins can share." % r.code)
                else:
                    self.fail(r)
                return
            if r.code == 201:
                self.notify("Invitation sent to %s. They can edit after accepting." % user)
            else:
                self.notify("Access updated for " + user)
            if after:
                after()
        self.load("PUT", "/repos/%s/collaborators/%s" % (full, G.urlenc(user)), {"permission": perm}, done)

    # ------------------------------------------------------------ create / edit
    def scr_new_repo(self):
        ref = {}

        def build(b):
            ref["name"] = b.field("Repository name (required)")
            ref["desc"] = b.field("Description (optional)")
            ref["priv"] = b.check("Private repository (recommended)", True)
            ref["readme"] = b.check("Add a README file", True)

        def create():
            name = ref["name"].GetValue().strip()
            if not name:
                self.notify("Repository name is required")
                return
            body = {"name": name, "description": ref["desc"].GetValue().strip(),
                    "private": ref["priv"].GetValue(), "auto_init": ref["readme"].GetValue()}

            def done(r):
                if not r.ok or not isinstance(r.data, dict):
                    self.fail(r)
                    return
                self.settings.repos = None
                self.notify("Repository created: " + r.data["full_name"])
                self.pop_replace(self.scr_files, r.data["full_name"], branch_of(r.data), "", False)
            self.load("POST", "/user/repos", body, done, always=True)
        self.screen("Create repository", build, footer=[("Create", create)])

    def scr_edit_repo(self, r):
        full = r["full_name"]
        ref = {}

        def build(b):
            ref["name"] = b.field("Repository name", r.get("name") or "")
            ref["desc"] = b.field("Description", r.get("description") or "")
            ref["priv"] = b.check("Private repository", r.get("private"))

        def save():
            name = ref["name"].GetValue().strip()
            if not name:
                self.notify("Repository name is required")
                return
            body = {"name": name, "description": ref["desc"].GetValue().strip(), "private": ref["priv"].GetValue()}

            def done(x):
                if not x.ok:
                    self.fail(x)
                    return
                self.settings.repos = None
                self.notify("Repository updated")
                self.back()
            self.load("PATCH", "/repos/" + full, body, done, always=True)
        self.screen("Edit repository: " + full, build, footer=[("Save", save)])

    # ------------------------------------------------------------ branches
    def scr_branches(self, full, current):
        def build(b):
            b.heading("Select a branch")
            lb = b.lst("Branches", on_open=lambda name: self.pop_replace(self.scr_files, full, name, "", False))

            def done(r):
                if not r.ok or not isinstance(r.data, list):
                    self.fail(r)
                    return
                if not r.data:
                    self.notify("No branches found. Repository may be empty.")
                lb.set([(x["name"] + (" (current)" if x["name"] == current else ""), x["name"]) for x in r.data])
            self.get("/repos/%s/branches?per_page=100" % full, done)

        def new_branch():
            nb = self.ask("New branch name from " + current, "feature-name")
            if nb is None:
                return
            nb = "-".join(nb.split())
            if not nb:
                return

            def got(r):
                obj = (r.data or {}).get("object") if isinstance(r.data, dict) else None
                if not r.ok or not obj:
                    self.fail(r)
                    return

                def made(r2):
                    if not r2.ok:
                        self.fail(r2)
                        return
                    self.notify("Branch created: " + nb)
                    self.pop_replace(self.scr_files, full, nb, "", False)
                self.load("POST", "/repos/%s/git/refs" % full, {"ref": "refs/heads/" + nb, "sha": obj["sha"]}, made, always=True)
            self.get("/repos/%s/git/ref/heads/%s" % (full, G.enc_path(current)), got)
        self.screen("Branches: " + full, build, footer=[("New Branch", new_branch), ("Refresh", self.refresh)])

    # ------------------------------------------------------------ permissions
    def scr_collabs(self, full):
        def build(b):
            vis = b.heading("Visibility")
            b.heading("People with access")
            lb = b.lst("People with access", on_open=lambda u: person_menu(u))
            inv_head = b.heading("Pending invitations")
            ilb = b.lst("Pending invitations", on_open=lambda i: cancel_inv(i), height=150)

            def person_menu(u):
                login = u["login"]
                if login == self.settings.user:
                    self.notify("This is your own account")
                    return
                k = self.choose(login, ["Change permission", "Remove access"])
                if k == 0:
                    perms = ["pull", "triage", "push", "maintain", "admin"]
                    p = self.choose("Permission for " + login, ["Read only", "Triage", "Write", "Maintain", "Admin"])
                    if p is not None:
                        self.grant(full, login, perms[p], self.refresh)
                elif k == 1:
                    if self.confirm("Remove collaborator", "Remove %s from this repository?" % login):
                        def done(x):
                            if not x.ok:
                                self.fail(x)
                                return
                            self.notify("Collaborator removed")
                            self.refresh()
                        self.load("DELETE", "/repos/%s/collaborators/%s" % (full, G.urlenc(login)), None, done, always=True)

            def cancel_inv(i):
                who = ((i.get("invitee") or {}).get("login")) or "user"
                if self.confirm("Cancel invitation", "Cancel invitation for %s?" % who):
                    def done(x):
                        if not x.ok:
                            self.fail(x)
                            return
                        self.notify("Invitation cancelled")
                        self.refresh()
                    self.load("DELETE", "/repos/%s/invitations/%s" % (full, i["id"]), None, done, always=True)

            def repo_done(r):
                if r.ok and isinstance(r.data, dict):
                    priv = bool(r.data.get("private"))
                    self.settext(vis, "Visibility: %s" % ("Private" if priv else "Public"))

                    def toggle():
                        def done(x):
                            if not x.ok:
                                self.fail(x)
                                return
                            self.settings.repos = None
                            self.notify("Visibility changed")
                            self.refresh()
                        self.load("PATCH", "/repos/" + full, {"private": not priv}, done, always=True)
                    ref_toggle["fn"] = toggle
            ref_toggle = {}
            b.button("Switch visibility (private / public)", lambda: ref_toggle["fn"]() if "fn" in ref_toggle else self.notify("Please wait"))
            self.get("/repos/" + full, repo_done)

            def collab_done(r):
                if not r.ok or not isinstance(r.data, list):
                    self.fail(r)
                    return
                lb.set([("%s, %s" % (u["login"], u.get("role_name") or "member"), u) for u in r.data])

                def inv_done(r2):
                    inv = r2.data if r2.ok and isinstance(r2.data, list) else []
                    self.settext(inv_head, "Pending invitations, %d" % len(inv))
                    ilb.set([("%s, %s, press Enter to cancel" % (((i.get("invitee") or {}).get("login")) or "user",
                                                                i.get("permissions")), i) for i in inv])
                self.get("/repos/%s/invitations" % full, inv_done)
            self.get("/repos/%s/collaborators?per_page=100" % full, collab_done)
        self.screen("Permissions: " + full, build, footer=[
            ("Add User", lambda: self.add_collab(full, self.refresh, False)), ("Refresh", self.refresh)])

    # ------------------------------------------------------------ commits
    def scr_commits(self, full, branch):
        def build(b):
            b.text("Branch: " + branch)
            head = b.heading("Recent commits")
            lb = b.lst("Commits", on_open=lambda it: commit_menu(it))

            def commit_menu(it):
                sha = it.get("sha") or ""
                cm = it.get("commit") or {}
                msg = cm.get("message") or "No message"
                author = (cm.get("author") or {}).get("name") or (it.get("author") or {}).get("login") or "Unknown"
                date = (cm.get("author") or {}).get("date") or ""
                k = self.choose("Commit " + sha[:7], ["View commit details and files", "Copy commit SHA",
                                                      "Copy commit message", "Open on GitHub"])
                if k == 0:
                    def got(r):
                        d = r.data if r.ok and isinstance(r.data, dict) else None
                        if d is None:
                            self.fail(r)
                            return
                        out = ["Commit: " + sha, "Author: " + author, "Date: " + date, "", "Message:", msg, ""]
                        st = d.get("stats")
                        if isinstance(st, dict):
                            out.append("Changes: +%s / -%s" % (st.get("additions", 0), st.get("deletions", 0)))
                        fl = d.get("files") or []
                        if fl:
                            out += ["", "Changed files (%d):" % len(fl)]
                            out += ["- %s: %s" % (f.get("status") or "modified", f.get("filename")) for f in fl]
                        self.go(self.scr_text, "Commit " + sha[:7], "\n".join(out))
                    self.get("/repos/%s/commits/%s" % (full, sha), got)
                elif k == 1:
                    self.copy(sha, "Commit SHA")
                elif k == 2:
                    self.copy(msg, "Commit message")
                elif k == 3 and it.get("html_url"):
                    self.open_url(it["html_url"])

            def done(r):
                if not r.ok or not isinstance(r.data, list):
                    self.fail(r)
                    return
                self.settext(head, "%d recent commits" % len(r.data))
                rows = []
                for it in r.data:
                    cm = it.get("commit") or {}
                    first = (cm.get("message") or "No message").split("\n")[0]
                    author = (cm.get("author") or {}).get("name") or (it.get("author") or {}).get("login") or "Unknown"
                    rows.append(("%s, by %s, %s" % (first, author, G.short((cm.get("author") or {}).get("date"))), it))
                lb.set(rows)
            self.get("/repos/%s/commits?sha=%s&per_page=20" % (full, G.urlenc(branch)), done)
        self.screen("Commits: " + full, build, footer=[
            ("Refresh", self.refresh), ("Branches", lambda: self.go(self.scr_branches, full, branch)),
            ("Home", self.go_home)])

    # ------------------------------------------------------------ releases
    def scr_new_release(self, full, branch):
        ref = {}

        def build(b):
            b.text("Target branch: " + branch)
            ref["tag"] = b.field("Tag version (example: v1.0.0)", "v1.0.0")
            ref["name"] = b.field("Release title", "Release v1.0.0")
            ref["body"] = b.field("Release notes", "", multi=True)
            ref["pre"] = b.check("Mark as pre-release", False)

        def publish():
            tag = ref["tag"].GetValue().strip()
            if not tag:
                self.notify("Tag version is required")
                return
            body = {"tag_name": tag, "target_commitish": branch, "name": ref["name"].GetValue().strip() or tag,
                    "body": ref["body"].GetValue(), "prerelease": ref["pre"].GetValue()}

            def done(r):
                if not r.ok:
                    self.fail(r)
                    return
                self.notify("Release published: " + tag)
                self.pop_replace(self.scr_releases, full, branch)
            self.load("POST", "/repos/%s/releases" % full, body, done, always=True)
        self.screen("New release: " + full, build, footer=[("Publish", publish)])

    def scr_releases(self, full, branch):
        def build(b):
            head = b.heading("Releases")
            lb = b.lst("Releases", on_open=lambda rel: rel_menu(rel))

            def rel_menu(rel):
                tag = rel.get("tag_name") or "tag"
                rname = rel.get("name") or tag
                assets = rel.get("assets") or []
                opts, acts = [], []
                for a in assets:
                    aname = a.get("name") or "file"
                    isapk = aname.lower().endswith(".apk")
                    dest = os.path.join(G.apk_dir() if isapk else os.path.join(G.download_dir(), G.safe_name(full)),
                                        (G.safe_name(full) + "_" + G.safe_name(aname)) if isapk else G.safe_name(aname))
                    opts.append("Download: %s (%s)" % (aname, G.fmt_size(a.get("size"))))
                    acts.append(lambda u=a.get("url"), d=dest: self.download(u, d, "application/octet-stream"))
                opts.append("View release notes")
                acts.append(lambda: self.go(self.scr_text, "Release " + tag, rname + "\n\n" + (rel.get("body") or "No release notes.")))
                opts.append("Copy release URL")
                acts.append(lambda: self.copy(rel.get("html_url") or "https://github.com/%s/releases/tag/%s" % (full, tag), "Release URL"))
                opts.append("Delete release")

                def delete():
                    if self.confirm("Delete release", "Delete release %s?" % tag):
                        def done(x):
                            if not x.ok:
                                self.fail(x)
                                return
                            self.notify("Release deleted")
                            self.refresh()
                        self.load("DELETE", "/repos/%s/releases/%s" % (full, rel.get("id")), None, done, always=True)
                acts.append(delete)
                i = self.choose(rname, opts)
                if i is not None:
                    acts[i]()

            def done(r):
                if not r.ok or not isinstance(r.data, list):
                    self.fail(r)
                    return
                self.settext(head, "%d releases" % len(r.data))
                if not r.data:
                    self.notify("No releases yet. Use New to publish one.")
                lb.set([("%s, tag %s, %d assets, %s" % (rel.get("name") or rel.get("tag_name"), rel.get("tag_name"),
                                                         len(rel.get("assets") or []),
                                                         G.short(rel.get("published_at") or rel.get("created_at"))), rel)
                        for rel in r.data])
            self.get("/repos/%s/releases?per_page=20" % full, done)
        self.screen("Releases: " + full, build, footer=[
            ("New", lambda: self.go(self.scr_new_release, full, branch)), ("Refresh", self.refresh),
            ("Home", self.go_home)])

    # ------------------------------------------------------------ files
    def scr_files(self, full, branch, path, ro):
        def build(b):
            b.text("Branch: " + branch)
            if path == "APK":
                b.text("Select an APK, then choose download. Saved in: " + G.apk_dir())
            if path == "":
                b.button("Download APK, EXE, NVDA add-on and other files", lambda: self.go(self.scr_downloads, full, branch))
                b.button("Download complete source code (ZIP)", lambda: self.source_zip(full, branch, False))
                b.button("Download source code with libraries (submodules)", lambda: self.source_zip(full, branch, True))
            items = []
            ref = {}

            def render():
                q = ref["fq"].GetValue().strip().lower()
                rows = []
                for it in items:
                    if q and q not in it["name"].lower():
                        continue
                    if it.get("type") == "dir":
                        rows.append(("Folder, " + it["name"], it))
                    else:
                        rows.append(("%s, %s" % (it["name"], G.fmt_size(it.get("size"))), it))
                ref["lb"].set(rows)
                self.settext(ref["head"], "Contents, %d items" % len(rows))
                self.notify("%d items shown" % len(rows))

            def opened(it):
                if it.get("type") == "dir":
                    self.go(self.scr_files, full, branch, it["path"], ro)
                else:
                    self.file_menu(full, branch, path, it, ro)

            ref["fq"] = b.field("Filter files in this folder", enter=render)
            b.row([("Filter", render), ("Clear", lambda: (ref["fq"].SetValue(""), render())), ("Refresh", self.refresh)])
            ref["head"] = b.heading("Contents")
            ref["lb"] = b.lst("Contents", on_open=opened,
                              on_menu=lambda it: self.folder_menu(full, branch, path, it, ro) if it.get("type") == "dir"
                              else self.file_menu(full, branch, path, it, ro))

            def done(r):
                if not r.ok:
                    if r.code == 404:
                        if path == "APK":
                            self.notify("No APK folder yet. Use Build first.")
                        else:
                            self.notify("Nothing here." if ro else "Empty folder. Use Attach or More to add files.")
                    else:
                        self.fail(r)
                    return
                if not isinstance(r.data, list):
                    self.notify("This path points to a single file.")
                    return
                items.extend(r.data)
                items.sort(key=lambda x: (0 if x.get("type") == "dir" else 1, x["name"].lower()))
                render()
            self.get("/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(path), G.urlenc(branch)), done)

        if ro:
            footer = [("Downloads", lambda: self.go(self.scr_downloads, full, branch)),
                      ("Source", lambda: self.go(self.scr_source, full, branch))]
        else:
            footer = [("Attach", lambda: self.attach(full, branch, path)),
                      ("Build", lambda: self.prompt_build(full, branch)),
                      ("Actions", lambda: self.go(self.scr_actions, full, branch)),
                      ("More", lambda: self.more_menu(full, branch, path))]
        self.screen(full + ("/" + path if path else ""), build, footer=footer)

    def folder_menu(self, full, branch, path, it, ro):
        p, name = it["path"], it["name"]
        if ro:
            k = self.choose("Folder: " + name, ["Open folder", "Copy path"])
            if k == 0:
                self.go(self.scr_files, full, branch, p, ro)
            elif k == 1:
                self.copy(p, "Folder path")
        else:
            k = self.choose("Folder: " + name, ["Open folder", "Copy path", "Delete folder"])
            if k == 0:
                self.go(self.scr_files, full, branch, p, ro)
            elif k == 1:
                self.copy(p, "Folder path")
            elif k == 2:
                self.delete_folder(full, branch, p)

    def file_menu(self, full, branch, path, it, ro):
        name, p, sha = it["name"], it["path"], it.get("sha")
        isapk = name.lower().endswith(".apk")
        istxt = G.is_text_file(name)
        raw = "https://raw.githubusercontent.com/%s/%s/%s" % (full, G.urlenc(branch), G.enc_path(p))
        api_url = G.API + "/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(p), G.urlenc(branch))
        dest = os.path.join(G.apk_dir(), G.safe_name(full) + "_" + G.safe_name(name)) if isapk else \
            os.path.join(G.download_dir(), G.safe_name(full), G.safe_name(name))
        opts, acts = [], []
        if not isapk:
            if not ro:
                opts.append("View or edit file")
                acts.append(lambda: self.go(self.scr_view_file, full, branch, p))
            if istxt:
                opts.append("View source code (copy)")

                def view():
                    if (it.get("size") or 0) > 1000000:
                        self.notify("This file is larger than 1 MB. Use Download instead.")
                    else:
                        self.view_source(full, branch, p)
                acts.append(view)
        opts.append("Download to computer")
        acts.append(lambda: self.download(api_url, dest, "application/vnd.github.raw"))
        opts.append("Copy raw URL")
        acts.append(lambda: self.copy(raw, "Raw URL"))
        opts.append("Copy path")
        acts.append(lambda: self.copy(p, "File path"))
        if not ro:
            opts.append("Delete file")

            def delete():
                if self.confirm("Delete file", "Delete %s?" % p):
                    def done(r):
                        if not r.ok:
                            self.fail(r)
                            return
                        self.notify("File deleted")
                        self.refresh()
                    self.load("DELETE", "/repos/%s/contents/%s" % (full, G.enc_path(p)),
                              {"message": "Delete " + p, "sha": sha, "branch": branch}, done, always=True)
            acts.append(delete)
        i = self.choose(name, opts)
        if i is not None:
            acts[i]()

    def more_menu(self, full, branch, path):
        opts = ["New file", "New folder", "Signing Key Setup for this repo", "My Signing Key", "APK folder",
                "Commits history", "Releases", "Branches", "Permissions and sharing", "Download repository ZIP",
                "Copy repository URL", "Source code (read and copy)", "Downloads (APK, EXE, ZIP, releases)",
                "Download source code with libraries (submodules)"]
        acts = [lambda: self.go(self.scr_new_file, full, branch, path),
                lambda: self.new_folder(full, branch, path),
                lambda: self.go(self.scr_signing, full, branch),
                lambda: self.go(self.scr_key_profile, None),
                lambda: self.go(self.scr_files, full, branch, "APK", False),
                lambda: self.go(self.scr_commits, full, branch),
                lambda: self.go(self.scr_releases, full, branch),
                lambda: self.go(self.scr_branches, full, branch),
                lambda: self.go(self.scr_collabs, full),
                lambda: self.source_zip(full, branch, False),
                lambda: self.copy("https://github.com/" + full, "Repository URL"),
                lambda: self.go(self.scr_source, full, branch),
                lambda: self.go(self.scr_downloads, full, branch),
                lambda: self.source_zip(full, branch, True)]
        if path:
            opts.append("Go to repository root")
            acts.append(lambda: self.go(self.scr_files, full, branch, "", False))
        opts.append("Go to Home")
        acts.append(self.go_home)
        i = self.choose("Repository options", opts)
        if i is not None:
            acts[i]()

    def new_folder(self, full, branch, path):
        name = self.ask("New folder name", "folder-name")
        if name is None:
            return
        name = name.strip().strip("/")
        if not name:
            return
        p = (path + "/" if path else "") + name + "/.gitkeep"

        def done(r):
            if not r.ok:
                self.fail(r)
                return
            self.notify("Folder created")
            self.refresh()
        self.run(lambda job: G.put_text(self.gh, full, p, branch, "", "Create folder " + name), done, "Saving file", always=True)

    # ------------------------------------------------------------ view / edit / new file
    def scr_view_file(self, full, branch, path):
        state = {"content": None, "sha": None}
        file_name = path.split("/")[-1]

        def build(b):
            b.text("Path: " + path)
            holder = {}

            def done(r):
                d = r.data if r.ok and isinstance(r.data, dict) else None
                if d is None:
                    self.fail(r)
                    return
                if (d.get("size") or 0) > 524288:
                    self.notify("This file is larger than 512 KB. Use Download to save it.")
                    return
                try:
                    state["content"] = base64.b64decode("".join(str(d.get("content") or "").split())).decode("utf-8")
                except Exception:
                    self.notify("Binary file cannot be displayed as text. Use Download.")
                    return
                state["sha"] = d.get("sha")
                self.settext(holder["c"], state["content"])
                self.notify("File loaded")
            holder["c"] = b.block("Loading...", name="File content")
            self.get("/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(path), G.urlenc(branch)), done)

        def edit():
            if state["content"] is None:
                self.notify("File content not loaded for editing")
                return
            self.go(self.scr_edit_file, full, branch, path, state["content"], state["sha"])

        def copy():
            if state["content"] is None:
                self.notify("Nothing to copy")
                return
            self.copy(state["content"], "File content")

        def download():
            dest = os.path.join(G.download_dir(), G.safe_name(full), G.safe_name(file_name))
            self.download(G.API + "/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(path), G.urlenc(branch)),
                          dest, "application/vnd.github.raw")
        self.screen("File: " + file_name, build, footer=[("Edit", edit), ("Copy", copy), ("Download", download)])

    def scr_edit_file(self, full, branch, path, content, sha):
        ref = {}

        def build(b):
            ref["msg"] = b.field("Commit message", "Update " + path)
            ref["text"] = b.field("File content", content or "", multi=True)

        def save():
            msg = ref["msg"].GetValue().strip() or "Update " + path
            text = ref["text"].GetValue()

            def done(r):
                if not r.ok:
                    self.fail(r)
                    return
                self.notify("File saved")
                self.pop_replace(self.scr_view_file, full, branch, path)
            self.run(lambda job: G.put_text(self.gh, full, path, branch, text, msg, sha), done, "Saving file", always=True)

        def paste():
            clip = self.paste()
            if not clip:
                self.notify("Clipboard is empty")
                return
            cur = ref["text"].GetValue()
            if not cur:
                ref["text"].SetValue(clip)
                return
            i = self.choose("Paste clipboard into editor", ["Append to end", "Replace all content"])
            if i == 0:
                ref["text"].SetValue(cur + "\n" + clip)
            elif i == 1:
                ref["text"].SetValue(clip)
        self.screen("Edit: " + path, build, footer=[("Save", save), ("Paste", paste),
                                                     ("Copy", lambda: self.copy(ref["text"].GetValue(), "Editor content"))])

    def scr_new_file(self, full, branch, d):
        ref = {}

        def build(b):
            ref["name"] = b.field("File name (example: notes.txt)")
            ref["msg"] = b.field("Commit message", "Create file")
            ref["text"] = b.field("File content", "", multi=True)

        def create():
            name = ref["name"].GetValue().strip().strip("/")
            if not name:
                self.notify("File name is required")
                return
            p = (d + "/" if d else "") + name
            msg = ref["msg"].GetValue().strip() or "Create " + name
            text = ref["text"].GetValue()

            def done(r):
                if not r.ok:
                    self.fail(r)
                    return
                self.notify("File created")
                self.pop_replace(self.scr_files, full, branch, d, False)
            self.run(lambda job: G.put_text(self.gh, full, p, branch, text, msg), done, "Saving file", always=True)

        def paste():
            clip = self.paste()
            if not clip:
                self.notify("Clipboard is empty")
                return
            ref["text"].SetValue(clip)
        self.screen("New file", build, footer=[("Create", create), ("Paste", paste)])

    def delete_folder(self, full, branch, folder):
        def scan(job):
            return G.delete_folder_scan(self.gh, full, branch, folder)

        def scanned(res):
            targets, err = res
            if targets is None:
                self.notify(err)
                return
            if not targets:
                self.notify("Folder has no files to delete")
                return
            if len(targets) > 50:
                self.notify("Folder has %d files. Delete smaller subfolders or use GitHub web for safety." % len(targets))
                return
            if not self.confirm("Delete folder", "Delete folder %s and all %d files inside it?" % (folder, len(targets))):
                return

            def done(r):
                self.notify(r[1])
                self.refresh()
            self.run(lambda job: G.delete_files(self.gh, full, branch, targets, job.say, job.is_stopped),
                     done, "Deleting folder", always=True)
        self.run(scan, scanned, "Scanning folder contents", always=True)

    # ------------------------------------------------------------ attach (upload)
    def attach(self, full, branch, d):
        """Choose files or a folder from this computer. They go up right away, no commit message question."""
        i = self.choose("Attach from this computer", ["Choose files", "Choose a folder (with all its files)"])
        if i is None:
            return
        files = []
        used = set()
        if i == 0:
            for p in self.pick_files("Choose files to upload"):
                rel = os.path.basename(p)
                n = 2
                while rel in used:
                    rel = "%d_%s" % (n, os.path.basename(p))
                    n += 1
                used.add(rel)
                files.append({"abs": p, "rel": rel})
        else:
            folder = self.pick_folder("Choose the folder to upload")
            if folder:
                G.collect_folder(folder, os.path.basename(folder.rstrip("\\/")) or "folder", files)
                if len(files) >= G.MAX_FOLDER_FILES:
                    self.notify("Limit reached: only the first %d files are included." % G.MAX_FOLDER_FILES)
        if not files:
            self.notify("Nothing selected")
            return
        for f in files:
            try:
                if os.path.getsize(f["abs"]) > G.MAX_UPLOAD:
                    self.notify("%s is larger than 40 MB and cannot be uploaded." % f["rel"])
                    return
            except OSError:
                pass

        def work(job):
            return G.upload_files(self.gh, full, branch, d, G.DEFMSG, files, job.say, job.is_stopped)

        def done(res):
            self.notify(res[1])
            self.refresh()
        self.run(work, done, "Preparing upload", always=True)
