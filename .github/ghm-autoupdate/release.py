# GitHub Manager: build and publish an update release (kit version 7).
# Runs inside GitHub Actions for NVDA add-ons, Python, Lua and Java/Kotlin (JVM) projects.
# It adds the update checker to the build only (your repository files are not committed), sets the version,
# builds the file users download, and publishes a GitHub Release that the update checker reads.
import ast
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

kind = os.environ.get("GHM_KIND", "")
version = (os.environ.get("GHM_VERSION") or "1.0").strip()
notes = os.environ.get("GHM_NOTES") or ""
repo = os.environ.get("GITHUB_REPOSITORY", "")
run_no = int(os.environ.get("GITHUB_RUN_NUMBER", "1") or 1)
branch = os.environ.get("GHM_BRANCH", "")
dry = bool(os.environ.get("GHM_DRY"))
publish_it = (os.environ.get("GHM_PUBLISH", "true").strip().lower() != "false")
channel = (os.environ.get("GHM_CHANNEL") or "stable").strip().lower()
kit = os.path.dirname(os.path.abspath(__file__))
root = os.getcwd()
dist = os.path.join(root, "ghm_dist")
SKIP = {".git", ".github", "ghm_dist", "ghm_work", "ghm_builds", "ghm_pyi", "__pycache__", ".idea", "node_modules", ".venv", "venv", ".gradle", "ghm_update_backup"}
repo_name = (repo.split("/")[-1] if repo else "app") or "app"


def fail(msg):
    print("::error::" + msg)
    print(msg)
    sys.exit(1)


def read(p):
    with open(p, encoding="utf-8", errors="ignore") as f:
        return f.read()


def write(p, text):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def kit_text(name):
    return read(os.path.join(kit, name)).replace("__GHM_REPO__", repo)


def files(exts=None):
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP]
        for f in sorted(fn):
            if exts is None or f.lower().endswith(exts):
                yield os.path.join(dp, f)


def depth(p):
    return os.path.relpath(p, root).count(os.sep)


def shallowest(paths):
    paths = sorted(paths, key=lambda p: (depth(p), p))
    return paths[0] if paths else None


def run(cmd, cwd=None):
    print("$", " ".join(cmd))
    if dry:
        return
    r = subprocess.run(cmd, cwd=cwd or root)
    if r.returncode != 0:
        fail("Command failed: " + " ".join(cmd))


def zip_dir(src, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, dn, fn in os.walk(src):
            dn[:] = [d for d in dn if d not in SKIP]
            for f in sorted(fn):
                if f.endswith((".pyc", ".nvda-addon")) or os.path.abspath(os.path.join(dp, f)) == os.path.abspath(out):
                    continue
                if os.path.abspath(dp) == os.path.abspath(src) and f == "update.json":
                    continue
                full = os.path.join(dp, f)
                z.write(full, os.path.relpath(full, src).replace(os.sep, "/"))


def levels_up(d):
    return os.path.relpath(d, root).count(os.sep) + 1 if os.path.abspath(d) != os.path.abspath(root) else 0


# ------------------------------------------------------------------ NVDA add-on
def build_nvda():
    bv = shallowest([p for p in files(".py") if os.path.basename(p) == "buildVars.py"])
    if bv:
        project = os.path.dirname(bv)
        t = read(bv)
        t2 = re.sub(r'("addon_version"\s*:\s*)(["\']).*?\2', lambda m: m.group(1) + '"' + version + '"', t)
        t2 = re.sub(r'(?m)^(\s*addon_version\s*=\s*)(["\']).*?\2', lambda m: m.group(1) + '"' + version + '"', t2)
        write(bv, t2)
        write(os.path.join(project, "addon", "globalPlugins", "ghmUpdate", "__init__.py"), kit_text("nvda_ghmUpdate.py"))
        run([sys.executable, "-m", "pip", "install", "scons", "markdown"])
        run(["scons"], cwd=project)
        built = sorted(glob.glob(os.path.join(project, "*.nvda-addon")), key=os.path.getmtime)
        if not built and not dry:
            fail("scons did not create a .nvda-addon file")
        return built[-1] if built else os.path.join(dist, repo_name + "-" + version + ".nvda-addon")
    mf = shallowest([p for p in files() if os.path.basename(p).lower() == "manifest.ini"])
    if not mf:
        bundles = sorted(files(".nvda-addon"), key=os.path.getmtime)
        if not bundles:
            fail("No manifest.ini, buildVars.py or .nvda-addon file found: this does not look like an NVDA add-on.")
        work = os.path.join(root, "ghm_work", "addon")
        os.makedirs(work, exist_ok=True)
        with zipfile.ZipFile(bundles[-1]) as z:
            z.extractall(work)
        print("Auto Update: using the add-on file", os.path.relpath(bundles[-1], root))
        mf = os.path.join(work, "manifest.ini")
        if not os.path.isfile(mf):
            fail("The .nvda-addon file has no manifest.ini.")
    addon_root = os.path.dirname(mf)
    m = read(mf)
    if re.search(r"(?mi)^version\s*=", m):
        m = re.sub(r"(?mi)^(version\s*=).*$", lambda x: x.group(1) + " " + version, m)
    else:
        m = m.rstrip("\n") + "\nversion = " + version + "\n"
    write(mf, m)
    nm = re.search(r"(?mi)^name\s*=\s*(.+?)\s*$", m)
    name = re.sub(r"[^0-9A-Za-z._-]", "", nm.group(1).strip('"')) if nm else repo_name
    write(os.path.join(addon_root, "globalPlugins", "ghmUpdate", "__init__.py"), kit_text("nvda_ghmUpdate.py"))
    out = os.path.join(dist, (name or repo_name) + "-" + version + ".nvda-addon")
    zip_dir(addon_root, out)
    return out


# ------------------------------------------------------------------ Python
def find_py_entry():
    cands = [p for p in files(".py") if os.path.basename(p) not in ("setup.py", "conftest.py") and not os.path.basename(p).startswith(("ghm_", "test_"))]
    by_name = {}
    for p in cands:
        by_name.setdefault(os.path.basename(p), []).append(p)
    for n in ("main.py", "app.py", "__main__.py", "run.py", "cli.py", repo_name + ".py"):
        if n in by_name:
            return shallowest(by_name[n])
    mains = [p for p in cands if re.search(r"__name__\s*==\s*['\"]__main__['\"]", read(p))]
    return shallowest(mains)


def patch_py(path):
    src = read(path)
    if "ghm_update" in src:
        return
    lines = src.split("\n")
    at = 0
    while at < len(lines) and at < 2 and lines[at].startswith("#") and (lines[at].startswith("#!") or "coding" in lines[at]):
        at += 1
    try:
        tree = ast.parse(src)
        for i, node in enumerate(tree.body):
            is_doc = i == 0 and isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) and isinstance(node.value.value, str)
            is_future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
            if is_doc or is_future:
                at = max(at, node.end_lineno)
            else:
                break
    except SyntaxError:
        pass
    block = ["try:  # GitHub Manager Auto Update", "    import ghm_update", "    ghm_update.auto()", "except Exception:", "    pass"]
    write(path, "\n".join(lines[:at] + block + lines[at:]))


def build_python():
    entry = find_py_entry()
    if not entry:
        fail("No main Python file found (main.py, app.py or a file with if __name__ == '__main__').")
    d = os.path.dirname(entry)
    write(os.path.join(d, "ghm_update.py"), kit_text("ghm_update.py"))
    write(os.path.join(d, "ghm_version.py"), 'VERSION = "%s"\nROOT_UP = %d\n' % (version, levels_up(d)))
    patch_py(entry)
    print("Auto Update: entry =", os.path.relpath(entry, root))
    out = os.path.join(dist, repo_name + "-" + version + ".zip")
    zip_dir(root, out)
    return out


# ------------------------------------------------------------------ Lua
def lua_entry():
    lua = [p for p in files(".lua") if os.path.basename(p) not in ("ghm_update.lua", "ghm_version.lua")]
    by_name = {}
    for p in lua:
        by_name.setdefault(os.path.basename(p), []).append(p)
    for n in ("main.lua", "init.lua", "app.lua", "run.lua", repo_name + ".lua"):
        if n in by_name:
            return shallowest(by_name[n])

    def is_module(p):
        lines = [l.strip() for l in read(p).split("\n") if l.strip() and not l.strip().startswith("--")]
        return bool(lines) and lines[-1].startswith("return")

    programs = [p for p in lua if not is_module(p)] or lua
    programs.sort(key=lambda p: (depth(p), -os.path.getsize(p), p))
    return programs[0] if programs else None


LUA_HOOK = ('pcall(function() local d = (debug.getinfo(1, "S").source:match("^@(.*)[/\\\\]") or "."); '
            'package.path = d .. "/?.lua;" .. package.path; require("ghm_update").auto() end) -- GitHub Manager Auto Update')


def make_bundle(out):
    """One file with every project file: @@GHM <length> <path> newline, the bytes, newline. The Lua updater needs no unzip."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as o:
        for p in files():
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel == "update.json" or rel.endswith(".nvda-addon"):
                continue
            data = open(p, "rb").read()
            o.write(("@@GHM %d %s\n" % (len(data), rel)).encode("utf-8"))
            o.write(data)
            o.write(b"\n")


def build_lua():
    entry = lua_entry()
    if not entry:
        fail("No .lua file found.")
    d = os.path.dirname(entry)
    write(os.path.join(d, "ghm_update.lua"), kit_text("ghm_update.lua"))
    v = version.replace("\\", "\\\\").replace('"', '\\"')
    write(os.path.join(d, "ghm_version.lua"), 'return { version = "%s", root_up = %d }\n' % (v, levels_up(d)))
    src = read(entry)
    if "ghm_update" not in src:
        lines = src.split("\n")
        at = 1 if lines and lines[0].startswith("#") else 0
        lines.insert(at, LUA_HOOK)
        write(entry, "\n".join(lines))
    print("Auto Update: entry =", os.path.relpath(entry, root))
    bundle = os.path.join(dist, repo_name + "-" + version + ".ghmbundle")
    make_bundle(bundle)
    zip_dir(root, os.path.join(dist, repo_name + "-" + version + ".zip"))
    return bundle, [os.path.join(dist, repo_name + "-" + version + ".zip")]


# ------------------------------------------------------------------ Java / Kotlin (JVM)
JAVA_MAIN = re.compile(r"(public\s+static\s+void\s+main\s*\([^)]*\)\s*(?:throws\s+[\w.,\s]+)?\{)")
KOTLIN_MAIN = re.compile(r"(fun\s+main\s*\([^)]*\)\s*(?::\s*Unit\s*)?\{)")


def build_jvm():
    main_file, is_kt = None, False
    for p in sorted(files((".java", ".kt")), key=lambda p: (depth(p), p)):
        t = read(p)
        if p.endswith(".java") and JAVA_MAIN.search(t):
            main_file, is_kt = p, False
            break
        if p.endswith(".kt") and KOTLIN_MAIN.search(t):
            main_file, is_kt = p, True
            break
    if not main_file:
        fail("No main() found in the .java or .kt files.")
    rel = main_file.replace(os.sep, "/")
    if "/src/main/" in rel:
        mod = rel.split("/src/main/")[0]
        mod = mod if mod else root
    else:
        fail("Expected the standard folder layout src/main/java (or src/main/kotlin).")
    mod = os.path.normpath(mod)
    write(os.path.join(mod, "src", "main", "java", "ghm", "GhmUpdate.java"), kit_text("GhmUpdate.java"))
    write(os.path.join(mod, "src", "main", "resources", "ghm_version.txt"), version + "\n")
    t = read(main_file)
    if "GhmUpdate" not in t:
        if is_kt:
            t = KOTLIN_MAIN.sub(lambda m: m.group(1) + " try { ghm.GhmUpdate.auto() } catch (t: Throwable) { }", t, count=1)
        else:
            t = JAVA_MAIN.sub(lambda m: m.group(1) + " try { ghm.GhmUpdate.auto(); } catch (Throwable ghmIgnored) { }", t, count=1)
        write(main_file, t)
    print("Auto Update: main =", os.path.relpath(main_file, root))
    build_dir = None
    for d in (mod, root):
        if os.path.isfile(os.path.join(d, "pom.xml")) or os.path.isfile(os.path.join(d, "build.gradle")) or os.path.isfile(os.path.join(d, "build.gradle.kts")):
            build_dir = d
            break
    if not build_dir:
        fail("No pom.xml or build.gradle found.")
    if os.path.isfile(os.path.join(build_dir, "pom.xml")):
        run(["mvn", "-B", "-q", "-DskipTests", "package"], cwd=build_dir)
    elif os.path.isfile(os.path.join(build_dir, "gradlew")):
        run(["bash", "gradlew", "build", "-x", "test", "--no-daemon"], cwd=build_dir)
    else:
        run(["gradle", "build", "-x", "test", "--no-daemon"], cwd=build_dir)
    jars = []
    for pat in ("**/target/*.jar", "**/build/libs/*.jar"):
        jars += glob.glob(os.path.join(build_dir, pat), recursive=True)
    jars = [j for j in jars if not re.search(r"sources|javadoc|original|tests", os.path.basename(j), re.I)]
    if not jars:
        fail("The build did not produce a .jar file.")
    fat = [j for j in jars if re.search(r"all|shaded|with-dependencies|fat", os.path.basename(j), re.I)]
    best = max(fat or jars, key=os.path.getsize)
    os.makedirs(dist, exist_ok=True)
    out = os.path.join(dist, os.path.basename(best))
    if not dry:
        shutil.copy(best, out)
    return out if not dry else best


# ------------------------------------------------------------------ Python -> Windows .exe
def build_pyexe():
    entry = find_py_entry()
    if not entry:
        fail("No main Python file found (main.py, app.py or a file with if __name__ == '__main__').")
    run([sys.executable, "-m", "pip", "install", "pyinstaller"])
    req = os.path.join(root, "requirements.txt")
    if os.path.isfile(req):
        run([sys.executable, "-m", "pip", "install", "-r", req])
    out_dir = os.path.join(root, "ghm_pyi")
    work = os.path.join(root, "ghm_work")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--name", repo_name,
         "--distpath", out_dir, "--workpath", work, "--specpath", work, entry])
    built = sorted(glob.glob(os.path.join(out_dir, "*")), key=os.path.getmtime)
    if not built and not dry:
        fail("PyInstaller did not create a file.")
    src = built[-1] if built else os.path.join(out_dir, repo_name + ".exe")
    ext = os.path.splitext(src)[1] or ".exe"
    out = os.path.join(dist, repo_name + "-" + version + ext)
    if not dry:
        os.makedirs(dist, exist_ok=True)
        shutil.copy(src, out)
    return out


# ------------------------------------------------------------------ publish
def esc(s):
    return s.replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def publish(asset, extras=()):
    name = os.path.basename(asset)
    size = os.path.getsize(asset) if os.path.exists(asset) else 0
    sha = sha256_file(asset) if os.path.exists(asset) else ""
    info = {"versionName": version, "version": version, "versionCode": run_no, "whatsNew": notes,
            "asset": name, "apk": name, "size": size, "sha256": sha, "channel": channel}
    os.makedirs(dist, exist_ok=True)
    jp, tp, np_ = os.path.join(dist, "update.json"), os.path.join(dist, "update.txt"), os.path.join(dist, "notes.txt")
    write(jp, json.dumps(info, indent=2, ensure_ascii=False) + "\n")
    write(tp, "versionName=%s\nversionCode=%d\nasset=%s\nsize=%d\nsha256=%s\nwhatsNew=%s\n" % (version, run_no, name, size, sha, esc(notes)))
    write(np_, (notes.strip() or "Update " + version) + "\n\n---\nversionCode: %d\n" % run_no)
    beta = channel == "beta"
    tag = "beta" if beta else "v" + re.sub(r"[^0-9A-Za-z._-]", "-", version)
    title = repo_name + " " + version + (" (beta)" if beta else "")
    print("Release", tag, "asset", name, size, "bytes", "sha256", sha[:12])
    cmd = ["gh", "release", "create", tag, asset] + list(extras) + [jp, tp, "--title", title, "--notes-file", np_]
    if beta:
        cmd.append("--prerelease")
    if branch:
        cmd += ["--target", branch]
    print("$", " ".join(cmd))
    if dry:
        return
    if beta:
        # the beta release always has the same tag: replace the old one
        subprocess.run(["gh", "release", "delete", "beta", "--yes", "--cleanup-tag"])
    if subprocess.run(cmd).returncode != 0:
        run(["gh", "release", "upload", tag, asset] + list(extras) + [jp, tp, "--clobber"])
        run(["gh", "release", "edit", tag, "--title", title, "--notes-file", np_])


def save_build(asset):
    """Build only (no release): keep the file in ghm_builds/ of the repository so the phone can download it."""
    out_dir = os.path.join(root, "ghm_builds")
    if os.path.exists(asset) and os.path.getsize(asset) > 95 * 1024 * 1024:
        fail("The file is larger than 95 MB and cannot be saved in the repository. Use Publish Update Release (Release assets take up to 2 GB).")
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir)
    shutil.copy(asset, out_dir)
    name = os.path.basename(asset)
    print("Build saved:", name)
    if dry:
        return
    run(["git", "config", "user.name", "github-actions[bot]"])
    run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])
    run(["git", "add", "-f", "ghm_builds"])
    run(["git", "commit", "-m", "Build " + name + " [skip ci]"])
    for _ in range(3):
        subprocess.run(["git", "pull", "--rebase", "--autostash"])
        if subprocess.run(["git", "push"]).returncode == 0:
            return
        time.sleep(3)
    fail("Could not push the build to the repository.")


builders = {"nvda": build_nvda, "python": build_python, "lua": build_lua, "jvm": build_jvm, "pyexe": build_pyexe}
if kind not in builders:
    fail("Unknown project kind: " + kind)
print("Auto Update release:", kind, version)
built = builders[kind]()
main_asset = built[0] if isinstance(built, tuple) else built
if publish_it:
    publish(main_asset, built[1] if isinstance(built, tuple) else ())
else:
    save_build(main_asset)
print("Done.")
