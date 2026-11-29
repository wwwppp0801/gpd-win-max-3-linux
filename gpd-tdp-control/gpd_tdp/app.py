import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gio  # noqa: E402

from . import config  # noqa: E402


class TdpApp(Adw.Application):
    def __init__(self, smoke=False):
        flags = Gio.ApplicationFlags.NON_UNIQUE if smoke else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id=config.APP_ID, flags=flags)
        self.smoke = smoke
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.PREFER_DARK)

    def do_activate(self):
        from .window import MainWindow

        win = self.get_active_window() or MainWindow(self)
        win.present()
        if self.smoke:
            GLib.timeout_add(1000, self._smoke_quit)

    def _smoke_quit(self):
        print("smoke-ok", flush=True)
        self.quit()
        return GLib.SOURCE_REMOVE


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    smoke = "--smoke" in argv
    argv = [a for a in argv if a != "--smoke"]
    GLib.set_prgname("gpd-tdp-control")
    GLib.set_application_name(config.APP_NAME)
    return TdpApp(smoke=smoke).run(argv)
