# -*- coding: UTF-8 -*-
# GitHub Manager for NVDA. Press Control+Shift+G to open it.
import wx
import gui
import globalPluginHandler
import scriptHandler
import ui
import addonHandler

try:
    addonHandler.initTranslation()
except Exception:
    pass


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    scriptCategory = "GitHub Manager"

    def __init__(self):
        super(GlobalPlugin, self).__init__()
        self.win = None

    @scriptHandler.script(
        description="Opens GitHub Manager (repositories, upload, search, follow, downloads, APK builds)",
        gesture="kb:control+shift+g",
        category="GitHub Manager",
    )
    def script_openGithubManager(self, gesture):
        wx.CallAfter(self.openWindow)

    def openWindow(self):
        try:
            if self.win is not None:
                try:
                    if self.win.IsIconized():
                        self.win.Iconize(False)
                    self.win.Show()
                    self.win.Raise()
                    return
                except Exception:
                    self.win = None
            from .app import Manager
            try:
                gui.mainFrame.prePopup()
            except Exception:
                pass
            self.win = Manager(self)
            self.win.start()
            self.win.Show()
            self.win.Raise()
            try:
                gui.mainFrame.postPopup()
            except Exception:
                pass
        except Exception as e:
            ui.message("GitHub Manager could not open: %s" % e)

    def terminate(self):
        try:
            if self.win is not None:
                self.win.Destroy()
        except Exception:
            pass
        self.win = None
        super(GlobalPlugin, self).terminate()
