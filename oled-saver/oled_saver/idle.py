"""GNOME Mutter IdleMonitor 与 SessionManager D-Bus 封装。"""

from __future__ import annotations

import sys
from typing import Callable

from gi.repository import Gio, GLib

IDLE_BUS_NAME = "org.gnome.Mutter.IdleMonitor"
IDLE_OBJECT_PATH = "/org/gnome/Mutter/IdleMonitor/Core"
IDLE_INTERFACE = "org.gnome.Mutter.IdleMonitor"

SESSION_BUS_NAME = "org.gnome.SessionManager"
SESSION_OBJECT_PATH = "/org/gnome/SessionManager"
SESSION_INTERFACE = "org.gnome.SessionManager"

# org.gnome.SessionManager Inhibit flags: 8 = Inhibit the session being marked as idle
INHIBIT_IDLE_FLAG = 8


class GnomeSessionHelper:
    """封装 GNOME 空闲监控与会话空闲抑制。"""

    def __init__(self, app_id: str) -> None:
        self._app_id = app_id
        self._bus: Gio.DBusConnection | None = None
        self._signal_sub_id: int | None = None
        self._watch_id: int | None = None
        self._inhibit_cookie: int | None = None
        self._on_idle: Callable[[], None] | None = None

    def connect(self) -> None:
        if self._bus is None:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def start_idle_watch(self, idle_seconds: float, on_idle: Callable[[], None]) -> int:
        """注册空闲监控；触发后自动回调 on_idle。"""
        self.connect()
        assert self._bus is not None
        self.stop_idle_watch()

        self._on_idle = on_idle
        if self._signal_sub_id is None:
            self._signal_sub_id = self._bus.signal_subscribe(
                IDLE_BUS_NAME,
                IDLE_INTERFACE,
                "WatchFired",
                IDLE_OBJECT_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._handle_watch_fired,
            )

        interval_ms = max(1000, int(round(idle_seconds * 1000)))
        res = self._bus.call_sync(
            IDLE_BUS_NAME,
            IDLE_OBJECT_PATH,
            IDLE_INTERFACE,
            "AddIdleWatch",
            GLib.Variant("(t)", (interval_ms,)),
            GLib.VariantType("(u)"),
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
        watch_id = int(res.unpack()[0])
        self._watch_id = watch_id
        return watch_id

    def stop_idle_watch(self) -> None:
        if self._bus is not None and self._watch_id is not None:
            try:
                self._bus.call_sync(
                    IDLE_BUS_NAME,
                    IDLE_OBJECT_PATH,
                    IDLE_INTERFACE,
                    "RemoveWatch",
                    GLib.Variant("(u)", (self._watch_id,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    3000,
                    None,
                )
            except GLib.Error:
                pass
            self._watch_id = None

    def _handle_watch_fired(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        params: GLib.Variant,
    ) -> None:
        fired_id = int(params.unpack()[0])
        if self._watch_id is not None and fired_id == self._watch_id:
            cb = self._on_idle
            if cb is not None:
                cb()

    def get_idletime(self) -> float:
        """返回当前空闲时间（秒）。"""
        self.connect()
        assert self._bus is not None
        res = self._bus.call_sync(
            IDLE_BUS_NAME,
            IDLE_OBJECT_PATH,
            IDLE_INTERFACE,
            "GetIdletime",
            None,
            GLib.VariantType("(t)"),
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return float(res.unpack()[0]) / 1000.0

    def is_idle_inhibited(self) -> bool:
        """检查是否已有其它程序持有 GNOME idle inhibit（flag=8）。"""
        try:
            self.connect()
            assert self._bus is not None
            res = self._bus.call_sync(
                SESSION_BUS_NAME,
                SESSION_OBJECT_PATH,
                SESSION_INTERFACE,
                "IsInhibited",
                GLib.Variant("(u)", (INHIBIT_IDLE_FLAG,)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            return bool(res.unpack()[0])
        except GLib.Error as exc:
            print(f"oled-saver: 查询 SessionManager.IsInhibited 失败: {exc}", file=sys.stderr)
            return False

    def inhibit_idle(self, reason: str = "oled-saver") -> int | None:
        """在屏保展示期间抑制 GNOME 熄屏/锁屏。"""
        if self._inhibit_cookie is not None:
            return self._inhibit_cookie
        try:
            self.connect()
            assert self._bus is not None
            res = self._bus.call_sync(
                SESSION_BUS_NAME,
                SESSION_OBJECT_PATH,
                SESSION_INTERFACE,
                "Inhibit",
                GLib.Variant("(susu)", (self._app_id, 0, reason, INHIBIT_IDLE_FLAG)),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            self._inhibit_cookie = int(res.unpack()[0])
            return self._inhibit_cookie
        except GLib.Error as exc:
            print(f"oled-saver: 调用 SessionManager.Inhibit 失败: {exc}", file=sys.stderr)
            return None

    def uninhibit_idle(self) -> None:
        """释放之前持有的 idle inhibit cookie。"""
        if self._inhibit_cookie is None or self._bus is None:
            self._inhibit_cookie = None
            return
        cookie = self._inhibit_cookie
        self._inhibit_cookie = None
        try:
            self._bus.call_sync(
                SESSION_BUS_NAME,
                SESSION_OBJECT_PATH,
                SESSION_INTERFACE,
                "Uninhibit",
                GLib.Variant("(u)", (cookie,)),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except GLib.Error as exc:
            print(f"oled-saver: 调用 SessionManager.Uninhibit 失败: {exc}", file=sys.stderr)

    def close(self) -> None:
        self.stop_idle_watch()
        self.uninhibit_idle()
        if self._bus is not None and self._signal_sub_id is not None:
            self._bus.signal_unsubscribe(self._signal_sub_id)
            self._signal_sub_id = None
