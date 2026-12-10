# GitHub Manager Auto Update for Python projects (kit version 7). Standard library only.
#
# Added to your project automatically when the release is built:  ghm_update.py (this file),
# ghm_version.py (the version of this build) and one line at the top of your main script that calls auto().
#   - auto() checks the latest GitHub Release in a background thread, retries after network errors,
#     remembers a found update, and prints "Update available" with What's new.
#   - python ghm_update.py check     shows if you are on the latest version
#   - python ghm_update.py update    downloads the new version and installs it over this program
#   - ghm_update.on_update = function(info)  lets a GUI program show its own dialog
# From your own code:  import ghm_update; ghm_update.check(); ghm_update.update()

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

REPO = "__GHM_REPO__"
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "ghm_update_state.json")
on_update = None  # optional callback(info) for GUI programs

try:
    import ghm_version as _gv
    VERSION = str(_gv.VERSION)
    ROOT_UP = int(getattr(_gv, "ROOT_UP", 0))
except Exception:
    VERSION, ROOT_UP = "0", 0


def app_root():
    root = HERE
    for _ in range(ROOT_UP):
        root = os.path.dirname(root)
    return root


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))) or (0,)


def _get(url, timeout=20):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GhmAutoUpdate"}), timeout=timeout)


beta = os.environ.get("GHM_CHANNEL", "").lower() == "beta"  # set ghm_update.beta = True for beta versions


def _fetch_from(base):
    try:
        with _get(base + "update.json") as r:
            info = json.loads(r.read().decode("utf-8"))
        info["_base"] = base
        return info
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch():
    """Latest release info (dict) or None when the repository has no release yet. Raises on network errors."""
    stable = _fetch_from("https://github.com/%s/releases/latest/download/" % REPO)
    if not beta:
        return stable
    try:
        b = _fetch_from("https://github.com/%s/releases/download/beta/" % REPO)
    except Exception:
        b = None
    if b and (not stable or _vtuple(b.get("version") or b.get("versionName")) > _vtuple(stable.get("version") or stable.get("versionName"))):
        return b
    return stable


def newer(info):
    return bool(info) and _vtuple(info.get("version") or info.get("versionName")) > _vtuple(VERSION)


def check():
    """Returns info when a newer version exists, otherwise None. Raises on network errors."""
    info = fetch()
    if newer(info):
        _save(info)
        return info
    _save(None)
    return None


def _save(info):
    try:
        if info:
            with open(STATE, "w", encoding="utf-8") as f:
                json.dump(info, f)
        elif os.path.exists(STATE):
            os.remove(STATE)
    except Exception:
        pass


def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            info = json.load(f)
        return info if newer(info) else None
    except Exception:
        return None


def describe(info):
    v = info.get("version") or info.get("versionName")
    text = "Update available: version %s (you have %s)." % (v, VERSION)
    notes = (info.get("whatsNew") or "").strip()
    if notes:
        text += "\nWhat's new:\n" + notes
    return text + "\nRun:  python %s update" % os.path.basename(__file__)


def _announce(info):
    if on_update:
        try:
            on_update(info)
            return
        except Exception:
            pass
    sys.stderr.write(describe(info) + "\n")


def update(info=None, restart=False):
    """Downloads the newest release and extracts it over this program. Returns the new version."""
    info = info or check()
    if not info:
        return None
    asset = info.get("asset") or info.get("apk")
    base = info.get("_base") or "https://github.com/%s/releases/latest/download/" % REPO
    url = base + urllib.parse.quote(asset)
    path = os.path.join(tempfile.gettempdir(), asset)
    last = None
    for attempt in range(3):
        try:
            digest = hashlib.sha256()
            with _get(url, 60) as r, open(path, "wb") as out:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
            if info.get("size") and os.path.getsize(path) != int(info["size"]):
                raise IOError("incomplete download")
            if info.get("sha256") and digest.hexdigest() != str(info["sha256"]).lower():
                raise IOError("the downloaded file is damaged (checksum does not match)")
            last = None
            break
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    if last:
        raise last
    root = app_root()
    backup = os.path.join(root, "ghm_update_backup")
    os.makedirs(backup, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        for m in z.infolist():
            name = m.filename.replace("\\", "/")
            if m.is_dir() or name.startswith("/") or ".." in name.split("/") or name == "ghm_update_state.json":
                continue
            target = os.path.join(root, *name.split("/"))
            if os.path.exists(target):
                keep = os.path.join(backup, *name.split("/"))
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                try:
                    with open(target, "rb") as s, open(keep, "wb") as d:
                        d.write(s.read())
                except Exception:
                    pass
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(m) as s, open(target, "wb") as d:
                d.write(s.read())
    _save(None)
    newv = info.get("version") or info.get("versionName")
    sys.stderr.write("Updated to version %s. Please restart the program.\n" % newv)
    if restart:
        os.execv(sys.executable, [sys.executable] + sys.argv)
    return newv


def _loop():
    stored = _load()
    if stored:
        _announce(stored)
    fails = 0
    while True:
        try:
            info = check()
            if info and (not stored or (stored.get("version") != info.get("version"))):
                _announce(info)
            return
        except Exception:
            fails += 1
            if fails > 6:
                return
            time.sleep(min(15 * 2 ** (fails - 1), 600))


def auto(callback=None):
    """Starts the background check. Safe to call at the top of any program."""
    global on_update
    if callback:
        on_update = callback
    t = threading.Thread(target=_loop, name="ghm-update", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    try:
        if cmd == "update":
            if not update():
                print("You are on the latest version (%s)." % VERSION)
        else:
            i = check()
            print(describe(i) if i else "You are on the latest version (%s)." % VERSION)
    except Exception as e:
        print("Could not check for updates: %s" % e)
        sys.exit(1)
