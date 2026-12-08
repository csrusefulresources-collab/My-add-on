# -*- coding: UTF-8 -*-
"""The complete GitHub Manager window: core plus all screens."""
from .base import BaseWin
from .scr_repo import RepoMixin
from .scr_explore import ExploreMixin
from .scr_build import BuildMixin


class Manager(BaseWin, RepoMixin, ExploreMixin, BuildMixin):
    """GitHub Manager window."""

    def start(self):
        if self.settings.token:
            self.go(self.scr_home)
        else:
            self.go(self.scr_login)
