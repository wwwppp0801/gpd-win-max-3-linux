"""GNOME 空闲查询、空闲抑制与通知勿扰的封装（只依赖 Gio，不加载 GTK）。"""

from __future__ import annotations

import sys

from gi.repository import Gio, GLib

# org.gnome.SessionManager Inhibit flags: 8 = 禁止会话进入空闲
INHIBIT_IDLE_FLAG = 8

IDLE_BUS_NAME = "org.gnome.Mutter.IdleMonitor"

_IDLE = (
    IDLE_BUS_NAME,
    "/org/gnome/Mutter/IdleMonitor/Core",
    "org.gnome.Mutter.IdleMonitor",
)
_SESSION = (
    "org.gnome.SessionManager",
    "/org/gnome/SessionManager",
    "org.gnome.SessionManager",
)


class GnomeSession:
    def __init__(self, app_id: str) -> None:
        self._app_id = app_id
        self._bus: Gio.DBusConnection | None = None
        self._cookie: int | None = None

    def _call(
        self, target: tuple[str, str, str], method: str, args: GLib.Variant | None = None
    ) -> tuple:
        if self._bus is None:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        result = self._bus.call_sync(
            *target, method, args, None, Gio.DBusCallFlags.NONE, 3000, None
        )
        return result.unpack()

    def get_idletime(self) -> float:
        """返回当前空闲时间（秒）。"""
        return self._call(_IDLE, "GetIdletime")[0] / 1000.0

    def is_idle_inhibited(self) -> bool:
        """是否已有其它程序（如视频播放器）抑制空闲。"""
        try:
            return bool(
                self._call(_SESSION, "IsInhibited", GLib.Variant("(u)", (INHIBIT_IDLE_FLAG,)))[0]
            )
        except GLib.Error as exc:
            print(f"oled-saver: 查询 SessionManager.IsInhibited 失败: {exc}", file=sys.stderr)
            return False

    def inhibit_idle(self) -> None:
        """抑制熄屏/锁屏；进程异常退出时 SessionManager 会随 D-Bus 断开自动释放。"""
        if self._cookie is not None:
            return
        args = GLib.Variant("(susu)", (self._app_id, 0, "oled-saver", INHIBIT_IDLE_FLAG))
        try:
            self._cookie = self._call(_SESSION, "Inhibit", args)[0]
        except GLib.Error as exc:
            print(f"oled-saver: 调用 SessionManager.Inhibit 失败: {exc}", file=sys.stderr)

    def uninhibit_idle(self) -> None:
        if self._cookie is None:
            return
        cookie, self._cookie = self._cookie, None
        try:
            self._call(_SESSION, "Uninhibit", GLib.Variant("(u)", (cookie,)))
        except GLib.Error as exc:
            print(f"oled-saver: 调用 SessionManager.Uninhibit 失败: {exc}", file=sys.stderr)


class NotificationGuard:
    """展示期间临时关闭通知横幅，结束时恢复原值。"""

    SCHEMA = "org.gnome.desktop.notifications"

    def __init__(self) -> None:
        self._settings: Gio.Settings | None = None

    def engage(self) -> None:
        source = Gio.SettingsSchemaSource.get_default()
        if self._settings is not None or source is None or not source.lookup(self.SCHEMA, True):
            return
        settings = Gio.Settings.new(self.SCHEMA)
        # 原本就是关闭状态时无需改动，也就不需要恢复
        if settings.get_boolean("show-banners"):
            settings.set_boolean("show-banners", False)
            self._settings = settings

    def release(self) -> None:
        if self._settings is None:
            return
        self._settings.set_boolean("show-banners", True)
        Gio.Settings.sync()
        self._settings = None
