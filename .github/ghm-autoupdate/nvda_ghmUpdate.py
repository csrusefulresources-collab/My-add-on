# -*- coding: UTF-8 -*-
# GitHub Manager Auto Update for NVDA add-ons (kit version 7).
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

import addonHandler
import hashlib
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


def _beta_file():
    import globalVars
    return os.path.join(globalVars.appArgs.configPath, "ghmUpdate-%s.beta" % REPO.replace("/", "_"))


def _beta_on():
    try:
        return os.path.isfile(_beta_file())
    except Exception:
        return False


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


def _fetch_info():
    """Newest release (stable, and beta when switched on), or None when nothing is published yet."""
    stable = _fetch_from("https://github.com/%s/releases/latest/download/" % REPO)
    if not _beta_on():
        return stable
    try:
        beta = _fetch_from("https://github.com/%s/releases/download/beta/" % REPO)
    except Exception:
        beta = None
    if beta and (not stable or _vtuple(beta.get("version") or beta.get("versionName")) > _vtuple(stable.get("version") or stable.get("versionName"))):
        return beta
    return stable


class _UpdateDialog(wx.Dialog):
    """What's new in a read-only, scrollable text box; two buttons: Later and Update."""

    def __init__(self, parent, title, header, notes):
        super().__init__(parent, title=title)
        sizer = wx.BoxSizer(wx.VERTICAL)
        label = wx.StaticText(self, label=header)
        label.Wrap(500)
        sizer.Add(label, 0, wx.ALL, 10)
        self.notes = None
        if notes:
            sizer.Add(wx.StaticText(self, label="What's new:"), 0, wx.LEFT | wx.RIGHT, 10)
            self.notes = wx.TextCtrl(self, value=notes, size=(520, 220), style=wx.TE_MULTILINE | wx.TE_READONLY)
            sizer.Add(self.notes, 1, wx.ALL | wx.EXPAND, 10)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        later = wx.Button(self, wx.ID_CANCEL, label="Later")
        update = wx.Button(self, wx.ID_OK, label="Update")
        buttons.Add(later, 0, wx.RIGHT, 10)
        buttons.Add(update)
        sizer.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 10)
        self.SetSizerAndFit(sizer)
        update.SetDefault()
        self.SetEscapeId(wx.ID_CANCEL)
        self.CentreOnScreen()
        (self.notes or update).SetFocus()


def _ask_update(header, notes, title):
    """True when the user chose Update."""
    try:
        gui.mainFrame.prePopup()
    except Exception:
        pass
    dlg = _UpdateDialog(gui.mainFrame, title, header, notes)
    try:
        return dlg.ShowModal() == wx.ID_OK
    finally:
        dlg.Destroy()
        try:
            gui.mainFrame.postPopup()
        except Exception:
            pass


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def __init__(self):
        super().__init__()
        self._name, self._version = _read_manifest()
        self._fails = 0
        self._timer = None
        self._busy = False
        self._shown = None
        self._menuItem = None
        self._betaItem = None
        self.scriptCategory = self._name
        try:
            tools = gui.mainFrame.sysTrayIcon.toolsMenu
            self._menuItem = tools.Append(wx.ID_ANY, "Check for updates: %s" % self._name)
            gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda evt: self._check(True), self._menuItem)
            self._betaItem = tools.AppendCheckItem(wx.ID_ANY, "Receive beta versions: %s" % self._name)
            self._betaItem.Check(_beta_on())
            gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._toggle_beta, self._betaItem)
        except Exception:
            logHandler.log.debugWarning("GHM update: cannot add menu item", exc_info=True)
        self._schedule(FIRST_CHECK_SECONDS)

    def terminate(self):
        try:
            if self._timer:
                self._timer.cancel()
            if self._menuItem:
                gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menuItem)
            if self._betaItem:
                gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._betaItem)
        except Exception:
            pass
        super().terminate()

    def _toggle_beta(self, evt):
        try:
            if _beta_on():
                os.remove(_beta_file())
            else:
                open(_beta_file(), "w").close()
            ui.message("Beta versions %s" % ("on" if _beta_on() else "off"))
        except Exception:
            logHandler.log.warning("GHM update: cannot change the beta setting", exc_info=True)
        self._check(True)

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
            logHandler.log.info("GHM update: %s installed=%s newest=%s" % (REPO, self._version, (info or {}).get("version")))
        except Exception as e:
            err = str(e) or e.__class__.__name__
            logHandler.log.info("GHM update: check failed: %s" % err)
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
        elif manual and not info:
            gui.messageBox("No published release was found on GitHub for %s yet.\nPublish a release from GitHub Manager first." % REPO,
                           "Update check: %s" % self._name, wx.OK | wx.ICON_INFORMATION)
        elif manual:
            gui.messageBox("You are using the latest version.\nInstalled: %s\nNewest on GitHub: %s" % (self._version, newest),
                           "Update check: %s" % self._name, wx.OK | wx.ICON_INFORMATION)

    # ---------------------------------------------------------------- installing
    def _offer(self, info, newest):
        notes = (info.get("whatsNew") or "").strip()
        header = "Version %s of %s is available. You have %s." % (newest, self._name, self._version)
        if _ask_update(header, notes, "Update available: %s" % self._name):
            asset = info.get("asset") or info.get("apk")
            ui.message("Downloading update")
            threading.Thread(target=self._download, args=(info, asset), daemon=True).start()

    def _download(self, info, asset):
        try:
            base = info.get("_base") or "https://github.com/%s/releases/latest/download/" % REPO
            url = base + urllib.parse.quote(asset)
            path = os.path.join(tempfile.gettempdir(), asset)
            digest = hashlib.sha256()
            with _get(url, 60) as r, open(path, "wb") as out:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
            expected = (info.get("sha256") or "").lower()
            if expected and digest.hexdigest() != expected:
                os.remove(path)
                raise IOError("the downloaded file is damaged (checksum does not match)")
            wx.CallAfter(self._install, path)
        except Exception as e:
            wx.CallAfter(gui.messageBox, "Download failed: %s\nPlease try again later." % e,
                         "Update: %s" % self._name, wx.OK | wx.ICON_ERROR)

    def _install(self, path):
        """Installs the downloaded add-on inside NVDA, then offers to restart NVDA so the update starts."""
        installed = False
        try:
            bundle = addonHandler.AddonBundle(path)
            previous = None
            for addon in addonHandler.getAvailableAddons():
                if not addon.isPendingRemove and bundle.name.lower() == addon.manifest["name"].lower():
                    previous = addon
                    break
            addonHandler.installAddonBundle(bundle)
            if previous is not None:
                previous.requestRemove()
            installed = True
            logHandler.log.info("GHM update: installed %s" % path)
        except Exception:
            logHandler.log.warning("GHM update: direct install failed, using NVDA's own installer", exc_info=True)
        if installed:
            if gui.messageBox(
                "%s was updated. NVDA must restart to start the new version.\n\nRestart NVDA now?" % self._name,
                "Update installed: %s" % self._name, wx.YES_NO | wx.YES_DEFAULT | wx.ICON_QUESTION) == wx.YES:
                try:
                    import core
                    core.restart()
                except Exception:
                    logHandler.log.warning("GHM update: restart failed", exc_info=True)
                    gui.messageBox("Please restart NVDA by hand (NVDA menu, Exit, Restart).", "Update: %s" % self._name)
            return
        # NVDA's own dialogs (they also offer the restart)
        for attempt in (self._nvda_install_dialog, self._nvda_remote_install):
            try:
                if attempt(path):
                    return
            except Exception:
                logHandler.log.warning("GHM update: install method failed", exc_info=True)
        try:
            os.startfile(path)
        except Exception:
            gui.messageBox("The update was downloaded to:\n%s\nOpen this file to install it." % path,
                           "Update: %s" % self._name, wx.OK | wx.ICON_INFORMATION)

    @staticmethod
    def _nvda_install_dialog(path):
        from gui import addonGui
        addonGui.installAddon(gui.mainFrame, path)
        return True

    @staticmethod
    def _nvda_remote_install(path):
        from gui import addonGui
        addonGui.handleRemoteAddonInstall(path)
        return True
