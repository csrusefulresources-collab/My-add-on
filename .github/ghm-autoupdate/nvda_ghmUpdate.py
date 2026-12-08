# -*- coding: UTF-8 -*-
# GitHub Manager Auto Update for NVDA add-ons (kit version 3).
# Added to the add-on automatically when it is built. It is a separate global plugin, so none of your own
# add-on code is changed. At NVDA start (after 30 seconds) and then every 6 hours it looks at the latest
# GitHub Release of this add-on. When a newer version exists it shows What's new and offers to download and
# install it. If the check fails (no network) it tries again with growing pauses. You can also check by hand
# from NVDA menu > Tools > "Check for updates", or assign a gesture in Input gestures.

import json
import os
import re
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

import globalPluginHandler
import gui
import logHandler
import scriptHandler
import ui
import wx

REPO = "__GHM_REPO__"
FIRST_CHECK_SECONDS = 30
RECHECK_SECONDS = 6 * 60 * 60


def _read_manifest():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    name, version = "add-on", "0"
    try:
        with open(os.path.join(root, "manifest.ini"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*(name|version)\s*=\s*(.*?)\s*$", line)
                if m:
                    if m.group(1) == "name":
                        name = m.group(2).strip('"')
                    else:
                        version = m.group(2).strip('"')
    except Exception:
        logHandler.log.debugWarning("GHM update: cannot read manifest", exc_info=True)
    return name, version


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))) or (0,)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "GhmAutoUpdate"})
    return urllib.request.urlopen(req, timeout=timeout)


def _fetch_info():
    """Returns the info dict of the latest release, or None when there is no release yet."""
    try:
        with _get("https://github.com/%s/releases/latest/download/update.json" % REPO) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def __init__(self):
        super().__init__()
        self._name, self._version = _read_manifest()
        self._fails = 0
        self._timer = None
        self._busy = False
        self._shown = None
        self._menuItem = None
        self.scriptCategory = self._name
        try:
            tools = gui.mainFrame.sysTrayIcon.toolsMenu
            self._menuItem = tools.Append(wx.ID_ANY, "Check for updates: %s" % self._name)
            gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda evt: self._check(True), self._menuItem)
        except Exception:
            logHandler.log.debugWarning("GHM update: cannot add menu item", exc_info=True)
        self._schedule(FIRST_CHECK_SECONDS)

    def terminate(self):
        try:
            if self._timer:
                self._timer.cancel()
            if self._menuItem:
                gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menuItem)
        except Exception:
            pass
        super().terminate()

    @scriptHandler.script(description="Check for updates of this add-on")
    def script_checkForUpdates(self, gesture):
        self._check(True)

    # ---------------------------------------------------------------- checking
    def _schedule(self, seconds):
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(seconds, lambda: self._check(False))
        self._timer.daemon = True
        self._timer.start()

    def _check(self, manual):
        if self._busy:
            return
        self._busy = True
        if manual:
            ui.message("Checking for updates")
        threading.Thread(target=self._worker, args=(manual,), daemon=True).start()

    def _worker(self, manual):
        info, err = None, None
        try:
            info = _fetch_info()
        except Exception as e:
            err = str(e) or e.__class__.__name__
        wx.CallAfter(self._done, info, err, manual)

    def _done(self, info, err, manual):
        self._busy = False
        if err:
            self._fails += 1
            self._schedule(min(30 * 2 ** (self._fails - 1), 600))
            if manual:
                gui.messageBox(
                    "Could not check for updates. Please check your internet connection and try again.\n(%s)" % err,
                    "Update check: %s" % self._name, wx.OK | wx.ICON_ERROR)
            return
        self._fails = 0
        self._schedule(RECHECK_SECONDS)
        newest = (info or {}).get("version") or (info or {}).get("versionName") or ""
        if info and _vtuple(newest) > _vtuple(self._version):
            if manual or self._shown != newest:
                self._shown = newest
                self._offer(info, newest)
        elif manual:
            gui.messageBox("You are using the latest version (%s)." % self._version,
                           "Update check: %s" % self._name, wx.OK | wx.ICON_INFORMATION)

    # ---------------------------------------------------------------- installing
    def _offer(self, info, newest):
        notes = (info.get("whatsNew") or "").strip()
        msg = "Version %s of %s is available. You have %s." % (newest, self._name, self._version)
        if notes:
            msg += "\n\nWhat's new:\n" + notes
        msg += "\n\nDownload and install it now?"
        if gui.messageBox(msg, "Update available: %s" % self._name, wx.YES_NO | wx.ICON_QUESTION) == wx.YES:
            asset = info.get("asset") or info.get("apk")
            ui.message("Downloading update")
            threading.Thread(target=self._download, args=(asset,), daemon=True).start()

    def _download(self, asset):
        try:
            url = "https://github.com/%s/releases/latest/download/%s" % (REPO, urllib.parse.quote(asset))
            path = os.path.join(tempfile.gettempdir(), asset)
            with _get(url, 60) as r, open(path, "wb") as out:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
            wx.CallAfter(self._install, path)
        except Exception as e:
            wx.CallAfter(gui.messageBox, "Download failed: %s\nPlease try again later." % e,
                         "Update: %s" % self._name, wx.OK | wx.ICON_ERROR)

    def _install(self, path):
        try:
            # NVDA opens its own "Install add-on" dialog for .nvda-addon files
            os.startfile(path)
        except Exception:
            gui.messageBox("The update was downloaded to:\n%s\nOpen this file to install it." % path,
                           "Update: %s" % self._name, wx.OK | wx.ICON_INFORMATION)
