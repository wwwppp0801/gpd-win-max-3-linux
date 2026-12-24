"""空闲守护进程：不加载 GTK / OpenGL，每次触发时拉起独立的展示子进程。

渲染栈（GTK、Mesa、驱动线程）只存在于子进程中，用户回来后随进程退出全部归还系统，
因此长期驻留的守护进程不可能因图形栈泄漏而增长。
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import sys

from gi.repository import Gio, GLib

from . import APP_ID
from .config import Config
from .idle import IDLE_BUS_NAME, GnomeSession, NotificationGuard

_RETRY_SECONDS = 5.0          # 被其它程序抑制或查询失败时的重试间隔
_FAILURE_BACKOFF = 60.0       # 展示进程异常退出后的退避


def next_check_delay(idle: float, threshold: float) -> float:
    """距离空闲阈值还有多久；期间无需任何轮询，因为空闲时间不可能增长得更快。"""
    return max(0.25, threshold - idle + 0.05)


class Daemon(Gio.Application):
    def __init__(self, cfg: Config, display_args: list[str]) -> None:
        super().__init__(application_id=APP_ID)
        self._cfg = cfg
        self._display_args = display_args
        self._session = GnomeSession(APP_ID)
        self._notifications = NotificationGuard()
        self._child: Gio.Subprocess | None = None
        self._timer_id = 0
        self._shell_seen = False

    def do_startup(self) -> None:
        Gio.Application.do_startup(self)
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)
        # 本进程没有 Wayland 连接，注销时不会被动退出，需要跟随 gnome-shell 结束
        Gio.bus_watch_name(
            Gio.BusType.SESSION, IDLE_BUS_NAME, Gio.BusNameWatcherFlags.NONE,
            self._on_shell_appeared, self._on_shell_vanished,
        )
        self.hold()
        self._schedule(0.25)

    def do_activate(self) -> None:
        """重复启动只会唤起已有实例，无需动作。"""

    def _on_shell_appeared(self, *_args: object) -> None:
        self._shell_seen = True

    def _on_shell_vanished(self, *_args: object) -> None:
        if self._shell_seen:
            self.quit()

    def _schedule(self, seconds: float) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
        self._timer_id = GLib.timeout_add(int(seconds * 1000), self._check)

    def _check(self) -> bool:
        self._timer_id = 0
        try:
            idle = self._session.get_idletime()
        except GLib.Error as exc:
            print(f"oled-saver: 读取空闲时间失败: {exc}", file=sys.stderr)
            self._schedule(_RETRY_SECONDS)
            return GLib.SOURCE_REMOVE
        if idle < self._cfg.idle_seconds:
            self._schedule(next_check_delay(idle, self._cfg.idle_seconds))
        elif self._session.is_idle_inhibited():
            self._schedule(_RETRY_SECONDS)
        else:
            self._show()
        return GLib.SOURCE_REMOVE

    def _show(self) -> None:
        launcher = Gio.SubprocessLauncher()
        paths = [str(Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", "")]
        launcher.setenv("PYTHONPATH", os.pathsep.join(filter(None, paths)), True)
        argv = [sys.executable, "-m", "oled_saver", "--preview", *self._display_args]
        try:
            self._child = launcher.spawnv(argv)
        except GLib.Error as exc:
            print(f"oled-saver: 启动展示进程失败: {exc}", file=sys.stderr)
            self._schedule(_FAILURE_BACKOFF)
            return
        # 守护进程也持有勿扰状态：即使展示进程崩溃，通知设置仍能恢复
        if self._cfg.suppress_notifications:
            self._notifications.engage()
        self._child.wait_async(None, self._on_child_exit)

    def _on_child_exit(self, child: Gio.Subprocess, result: Gio.AsyncResult) -> None:
        child.wait_finish(result)
        self._child = None
        self._notifications.release()
        self._schedule(0.25 if child.get_successful() else _FAILURE_BACKOFF)

    def _on_signal(self) -> bool:
        self.quit()
        return GLib.SOURCE_REMOVE

    def do_shutdown(self) -> None:
        if self._child is not None:
            self._child.send_signal(signal.SIGTERM)
            self._child.wait(None)
        self._notifications.release()
        Gio.Application.do_shutdown(self)


def run_daemon(cfg: Config, display_args: list[str]) -> int:
    return Daemon(cfg, display_args).run([])
