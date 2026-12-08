# -*- coding: UTF-8 -*-
"""Main window, screen builder, dialogs and background jobs (no GitHub logic here)."""
import os
import sys
import threading
import traceback
import webbrowser

import wx
import gui
import ui as nvdaUi

from . import ghapi as G


def speak(text):
    """Speaks through NVDA. Always called on the main thread."""
    try:
        nvdaUi.message(str(text))
    except Exception:
        pass


class Job(object):
    """Handle given to background work: report progress, check if the user pressed Stop."""

    def __init__(self, mgr):
        self.m = mgr
        self.stopped = False

    def say(self, msg):
        wx.CallAfter(self.m.set_status, msg)

    def is_stopped(self):
        return self.stopped


class LB(object):
    """A list with Open and Menu buttons. Enter or double click opens, the Applications key opens the menu."""

    def __init__(self, b, name, on_open, on_menu=None, height=300):
        self.m = b.m
        self.on_open = on_open
        self.on_menu = on_menu
        self.payload = []
        b.add(wx.StaticText(b.p, label=name))
        self.ctrl = wx.ListBox(b.p, style=wx.LB_SINGLE)
        self.ctrl.SetName(name)
        self.ctrl.SetMinSize((-1, height))
        b.add(self.ctrl, 1)
        self.ctrl.Bind(wx.EVT_LISTBOX_DCLICK, self._open)
        self.ctrl.Bind(wx.EVT_KEY_DOWN, self._key)
        if on_menu:
            self.ctrl.Bind(wx.EVT_CONTEXT_MENU, self._menu)
        buttons = [("Open", lambda: self._open(None))]
        if on_menu:
            buttons.append(("Menu", lambda: self._menu(None)))
        b.row(buttons)

    def set(self, rows):
        self.payload = [p for _l, p in rows]
        self.ctrl.Set([l for l, _p in rows])
        if rows:
            self.ctrl.SetSelection(0)

    def selected(self):
        i = self.ctrl.GetSelection()
        if i is None or i == wx.NOT_FOUND or i < 0 or i >= len(self.payload):
            return None
        return self.payload[i]

    def _open(self, evt):
        p = self.selected()
        if p is not None:
            self.m.call(lambda: self.on_open(p))
        else:
            self.m.notify("Nothing selected")

    def _menu(self, evt):
        p = self.selected()
        if p is not None and self.on_menu:
            self.m.call(lambda: self.on_menu(p))

    def _key(self, evt):
        code = evt.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._open(None)
        elif code == wx.WXK_MENU or (code == wx.WXK_F10 and evt.ShiftDown()):
            self._menu(None)
        else:
            evt.Skip()


class B(object):
    """Builds the controls of one screen, in tab order."""

    def __init__(self, m):
        self.m = m
        self.p = m.content
        self.sz = m.csizer
        self.first = None

    def add(self, w, prop=0):
        self.sz.Add(w, prop, wx.EXPAND | wx.ALL, 3)
        if self.first is None and w.AcceptsFocus():
            self.first = w
        return w

    def text(self, txt, bold=False, name=None):
        """Read only text. It can be reached with Tab and read line by line by NVDA."""
        t = str(txt)
        lines = t.count("\n") + 1 + sum(len(x) // 90 for x in t.split("\n"))
        style = wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_NONE
        if lines <= 10:
            style |= wx.TE_NO_VSCROLL
        c = wx.TextCtrl(self.p, value=t, style=style)
        c.SetName(name or (t.split("\n")[0][:60] or "Text"))
        c.SetMinSize((-1, 24 * min(lines, 10) + 8))
        if bold:
            f = c.GetFont()
            f.SetWeight(wx.FONTWEIGHT_BOLD)
            c.SetFont(f)
        return self.add(c)

    def heading(self, txt):
        return self.text(txt, bold=True)

    def block(self, txt, name="Content", height=420):
        """Large read only text (guide, source code, logs)."""
        c = wx.TextCtrl(self.p, value=str(txt), style=wx.TE_MULTILINE | wx.TE_READONLY)
        c.SetName(name)
        c.SetMinSize((-1, height))
        return self.add(c, 1)

    def field(self, label, value="", multi=False, password=False, enter=None):
        self.add(wx.StaticText(self.p, label=label))
        style = 0
        if multi:
            style |= wx.TE_MULTILINE
        if password:
            style |= wx.TE_PASSWORD
        if enter:
            style |= wx.TE_PROCESS_ENTER
        c = wx.TextCtrl(self.p, value=str(value or ""), style=style)
        c.SetName(label)
        if multi:
            c.SetMinSize((-1, 240))
        if enter:
            c.Bind(wx.EVT_TEXT_ENTER, lambda e: self.m.call(enter))
        return self.add(c)

    def check(self, text, checked=False):
        c = wx.CheckBox(self.p, label=text)
        c.SetValue(bool(checked))
        return self.add(c)

    def button(self, text, fn):
        b = wx.Button(self.p, label=text)
        b.Bind(wx.EVT_BUTTON, lambda e, f=fn: self.m.call(f))
        return self.add(b)

    def row(self, items):
        h = wx.BoxSizer(wx.HORIZONTAL)
        for text, fn in items:
            b = wx.Button(self.p, label=text)
            b.Bind(wx.EVT_BUTTON, lambda e, f=fn: self.m.call(f))
            h.Add(b, 1, wx.EXPAND | wx.ALL, 2)
            if self.first is None:
                self.first = b
        self.sz.Add(h, 0, wx.EXPAND)

    def lst(self, name, on_open, on_menu=None, height=300):
        return LB(self, name, on_open, on_menu, height)


class BaseWin(wx.Frame):
    def __init__(self, plugin):
        super(BaseWin, self).__init__(gui.mainFrame, title="GitHub Manager", size=(980, 740),
                                      style=wx.DEFAULT_FRAME_STYLE)
        self.plugin = plugin
        self.settings = G.Settings()
        self.settings.load()
        self.gh = G.Gh(self.settings)
        self.nav = []
        self.epoch = 0
        self.jobs = 0
        self.cur_job = None
        self.last_spoken = ""
        self.raise_errors = False

        root = wx.BoxSizer(wx.VERTICAL)
        self.header = wx.StaticText(self, label="GitHub Manager")
        f = self.header.GetFont()
        f.SetWeight(wx.FONTWEIGHT_BOLD)
        f.SetPointSize(f.GetPointSize() + 3)
        self.header.SetFont(f)
        root.Add(self.header, 0, wx.EXPAND | wx.ALL, 6)

        self.content = wx.ScrolledWindow(self, style=wx.VSCROLL)
        self.content.SetScrollRate(0, 20)
        self.csizer = wx.BoxSizer(wx.VERTICAL)
        self.content.SetSizer(self.csizer)
        root.Add(self.content, 1, wx.EXPAND)

        srow = wx.BoxSizer(wx.HORIZONTAL)
        self.status = wx.StaticText(self, label="Ready")
        srow.Add(self.status, 1, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
        self.stop_btn = wx.Button(self, label="Stop")
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        self.stop_btn.Hide()
        srow.Add(self.stop_btn, 0, wx.ALL, 2)
        root.Add(srow, 0, wx.EXPAND)

        self.foot = wx.Panel(self)
        self.fsizer = wx.BoxSizer(wx.HORIZONTAL)
        self.foot.SetSizer(self.fsizer)
        root.Add(self.foot, 0, wx.EXPAND | wx.ALL, 2)
        self.SetSizer(root)

        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)

    # ------------------------------------------------------------ keys and window
    def on_key(self, evt):
        code = evt.GetKeyCode()
        if code == wx.WXK_ESCAPE or (code == wx.WXK_LEFT and evt.AltDown()):
            self.back_or_close()
        elif code == wx.WXK_F5:
            self.refresh()
        else:
            evt.Skip()

    def on_close(self, evt):
        self.plugin.win = None
        self.Destroy()

    def close_window(self):
        self.Close()

    def back_or_close(self):
        if len(self.nav) > 1:
            self.back()
        else:
            self.close_window()

    def on_stop(self, evt):
        if self.cur_job is not None:
            self.cur_job.stopped = True
            self.notify("Stopping")

    # ------------------------------------------------------------ messages
    def set_status(self, msg):
        try:
            self.status.SetLabel(str(msg))
        except Exception:
            return
        if msg != self.last_spoken:
            self.last_spoken = msg
            speak(msg)

    def notify(self, msg):
        """Shows and always speaks a result."""
        try:
            self.status.SetLabel(str(msg))
        except Exception:
            pass
        self.last_spoken = msg
        speak(msg)

    def fail(self, resp):
        self.notify(G.err_text(resp))

    def error(self, text):
        if self.raise_errors:
            raise RuntimeError(text)
        self.notify("Error: " + str(text).strip().split("\n")[-1])

    def call(self, fn):
        try:
            fn()
        except Exception:
            if self.raise_errors:
                raise
            self.error(traceback.format_exc())

    # ------------------------------------------------------------ dialogs
    def choose(self, title, labels):
        dlg = wx.SingleChoiceDialog(self, title, title, list(labels))
        idx = None
        try:
            if dlg.ShowModal() == wx.ID_OK:
                idx = dlg.GetSelection()
        finally:
            dlg.Destroy()
        return idx

    def confirm(self, title, msg):
        dlg = wx.MessageDialog(self, msg, title, wx.YES_NO | wx.ICON_QUESTION)
        try:
            return dlg.ShowModal() == wx.ID_YES
        finally:
            dlg.Destroy()

    def info(self, title, msg):
        dlg = wx.MessageDialog(self, msg, title, wx.OK | wx.ICON_INFORMATION)
        try:
            dlg.ShowModal()
        finally:
            dlg.Destroy()

    def ask(self, title, label, value="", password=False):
        style = wx.OK | wx.CANCEL
        if password:
            style |= wx.TE_PASSWORD
        dlg = wx.TextEntryDialog(self, label, title, value, style=style)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                return dlg.GetValue()
        finally:
            dlg.Destroy()
        return None

    def pick_files(self, title, wildcard="*.*"):
        dlg = wx.FileDialog(self, title, wildcard=wildcard,
                            style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                return list(dlg.GetPaths())
        finally:
            dlg.Destroy()
        return []

    def pick_folder(self, title):
        dlg = wx.DirDialog(self, title, style=wx.DD_DIR_MUST_EXIST)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                return dlg.GetPath()
        finally:
            dlg.Destroy()
        return None

    # ------------------------------------------------------------ system
    def copy(self, text, what="Text"):
        ok = False
        try:
            if wx.TheClipboard.Open():
                wx.TheClipboard.SetData(wx.TextDataObject(str(text)))
                wx.TheClipboard.Close()
                ok = True
        except Exception:
            ok = False
        self.notify((what + " copied") if ok else "Copy failed")

    def paste(self):
        txt = ""
        try:
            if wx.TheClipboard.Open():
                d = wx.TextDataObject()
                if wx.TheClipboard.GetData(d):
                    txt = d.GetText()
                wx.TheClipboard.Close()
        except Exception:
            txt = ""
        return txt or ""

    def open_url(self, url):
        try:
            webbrowser.open(url)
        except Exception:
            self.notify("Cannot open browser")

    def open_path(self, path):
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)
            else:
                webbrowser.open("file://" + path)
        except Exception as e:
            self.notify("Cannot open: %s" % e)

    # ------------------------------------------------------------ navigation
    def go(self, fn, *args):
        self.nav.append((fn, args))
        fn(*args)

    def replace(self, fn, *args):
        if self.nav:
            self.nav[-1] = (fn, args)
        else:
            self.nav.append((fn, args))
        fn(*args)

    def back(self):
        if len(self.nav) > 1:
            self.nav.pop()
            fn, args = self.nav[-1]
            fn(*args)
        else:
            self.close_window()

    def pop_replace(self, fn, *args):
        if len(self.nav) > 1:
            self.nav.pop()
        self.replace(fn, *args)

    def refresh(self):
        if self.nav:
            fn, args = self.nav[-1]
            fn(*args)

    def go_home(self):
        self.nav = []
        self.go(self.scr_home)

    # ------------------------------------------------------------ screens
    def screen(self, title, build, footer=None, noback=False):
        self.epoch += 1
        self.content.Freeze()
        b = B(self)
        try:
            self.csizer.Clear(True)
            b = B(self)
            try:
                build(b)
            except Exception:
                if self.raise_errors:
                    raise
                b.text("Error: " + traceback.format_exc(limit=3), name="Error")
            self.fsizer.Clear(True)
            items = list(footer or [])
            if not noback and len(self.nav) > 1:
                items.append(("Back", self.back))
            for text, fn in items:
                btn = wx.Button(self.foot, label=text)
                btn.Bind(wx.EVT_BUTTON, lambda e, f=fn: self.call(f))
                self.fsizer.Add(btn, 1, wx.EXPAND | wx.ALL, 2)
        finally:
            self.content.Thaw()
        self.header.SetLabel(title)
        try:
            self.SetTitle(title + " - GitHub Manager")
        except Exception:
            pass
        self.content.Layout()
        self.content.FitInside()
        self.foot.Layout()
        self.Layout()
        speak(title)
        first = b.first
        if first is not None:
            wx.CallLater(250, self._focus, first)

    def _focus(self, w):
        try:
            w.SetFocus()
        except Exception:
            pass

    def scr_text(self, title, text):
        def build(b):
            shown = str(text)
            if len(shown) > 200000:
                shown = shown[:200000] + "\n\n... The text continues. Use Copy All to copy everything."
            b.block(shown, name=title)
        self.screen(title, build, footer=[("Copy All", lambda: self.copy(text, "Text"))])

    # ------------------------------------------------------------ background jobs
    def run(self, work, done=None, msg="Please wait", always=False):
        job = Job(self)
        ep = self.epoch
        self.jobs += 1
        self.cur_job = job
        self.set_status(msg)
        self.stop_btn.Show(True)
        self.Layout()

        def target():
            res, err = None, None
            try:
                res = work(job)
            except Exception:
                err = traceback.format_exc()
            wx.CallAfter(self._finish, job, res, err, done, ep, always)

        t = threading.Thread(target=target)
        t.daemon = True
        t.start()

    def _finish(self, job, res, err, done, ep, always):
        self.jobs = max(0, self.jobs - 1)
        if self.jobs == 0:
            self.stop_btn.Hide()
            self.cur_job = None
            try:
                self.status.SetLabel("Ready")
                self.Layout()
            except Exception:
                pass
        if err:
            self.error(err)
            return
        if done is not None and (always or ep == self.epoch):
            self.call(lambda: done(res))

    def load(self, method, path, body=None, done=None, msg="Please wait", always=False):
        self.run(lambda job: self.gh.req(method, path, body), done, msg, always)

    def get(self, path, done, msg="Please wait", always=False):
        self.load("GET", path, None, done, msg, always)

    # ------------------------------------------------------------ shared helpers
    def download(self, url, dest, accept=None, show_folder=True):
        def work(job):
            return G.download_file(self.gh, url, dest, accept, job.say, job.is_stopped)

        def done(r):
            if not r.ok:
                if not (r.code == 0 and r.text == "Stopped"):
                    self.fail(r)
                return
            self.notify("Saved to " + dest)
        self.run(work, done, "Downloading file", always=True)

    def view_source(self, full, branch, path):
        def done(r):
            if r.code != 200:
                self.fail(r)
                return
            self.go(self.scr_text, path, r.text)
        self.run(lambda job: self.gh.req("GET", "/repos/%s/contents/%s?ref=%s" % (full, G.enc_path(path), G.urlenc(branch)),
                                         accept="application/vnd.github.raw"), done, "Loading source code")

    def source_zip(self, full, branch, libs):
        def work(job):
            return G.download_source(self.gh, full, branch, libs, job.say, job.is_stopped)

        def done(res):
            self.notify(res[1])
        self.run(work, done, "Downloading source code", always=True)

    def settext(self, ctrl, text):
        try:
            ctrl.ChangeValue(str(text))
        except Exception:
            pass
