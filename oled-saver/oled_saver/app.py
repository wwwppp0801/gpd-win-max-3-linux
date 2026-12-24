"""全屏展示窗口：Gtk.GLArea + 按需唤醒的渲染循环。每次展示运行在独立进程里。"""

from __future__ import annotations

import math
import os
import signal
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID
from .anim import AnimationClock, FadeStateMachine, FramePacer
from .config import Config
from .gl_renderer import GLError, SceneRenderer
from .idle import GnomeSession, NotificationGuard

_CSS = "window { background: #000; }"


def _now() -> float:
    """单调时钟（秒），与 Gdk.FrameClock.get_frame_time() 同一时基。"""
    return GLib.get_monotonic_time() / 1_000_000.0


class SaverWindow(Gtk.ApplicationWindow):
    """无边框纯黑全屏动画窗口。"""

    def __init__(self, app: "SaverApp", cfg: Config) -> None:
        super().__init__(application=app, title="oled-saver", decorated=False)
        self._app = app
        self._cfg = cfg
        self._start_time = _now()
        self._clock = AnimationClock(self._start_time)
        self._state = FadeStateMachine(cfg.fade_in_seconds, cfg.fade_out_seconds)
        self._state.start(self._start_time)
        self._pacer = FramePacer(
            cfg.fps, cfg.idle_fps, cfg.dim_after_seconds, cfg.dim_brightness
        )
        self._renderer: SceneRenderer | None = None
        self._monitor: Gdk.Monitor | None = None
        self._fb_size: tuple[int, int] = (0, 0)
        self._wake_id = 0
        self._next_wake = 0.0
        self._pointer_origin: tuple[float, float] | None = None

        self.set_cursor(Gdk.Cursor.new_from_name("none", None))
        self._area = Gtk.GLArea(
            auto_render=False, has_depth_buffer=False, has_stencil_buffer=False,
            allowed_apis=Gdk.GLAPI.GLES,
        )
        self._area.set_required_version(3, 0)
        self._area.connect("realize", self._on_realize)
        self._area.connect("unrealize", self._on_unrealize)
        self._area.connect("resize", self._on_resize)
        self._area.connect("render", self._on_render)
        # 不要套 Gtk.GraphicsOffload：GTK 4.22 的 subsurface 路径每帧泄漏约 400 字节
        self.set_child(self._area)
        self._install_input_controllers()

        self.fullscreen()
        self.present()

    def _install_input_controllers(self) -> None:
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._on_input)
        click = Gtk.GestureClick(button=0)  # 任意鼠标键或触摸
        click.connect("pressed", self._on_input)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_input)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        for controller in (key, click, scroll, motion):
            self.add_controller(controller)

    def _on_input(self, *_args: object) -> bool:
        self.request_dismiss()
        return True

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if self._pointer_origin is None:
            self._pointer_origin = (x, y)
        elif math.dist(self._pointer_origin, (x, y)) >= self._cfg.motion_threshold:
            self.request_dismiss()

    def request_dismiss(self) -> None:
        self._state.request_dismiss(_now())

    def _on_realize(self, area: Gtk.GLArea) -> None:
        area.make_current()
        error = area.get_error()
        try:
            if error is not None:
                raise GLError(error.message)
            self._renderer = SceneRenderer(self._cfg)
        except GLError as exc:
            self._app.fail(f"无法初始化 OpenGL ES 3 渲染: {exc}")
            return
        surface = self.get_surface()
        self._monitor = self.get_display().get_monitor_at_surface(surface)
        surface.connect("enter-monitor", self._on_enter_monitor)

    def _on_enter_monitor(self, _surface: Gdk.Surface, monitor: Gdk.Monitor) -> None:
        self._monitor = monitor

    def _on_unrealize(self, area: Gtk.GLArea) -> None:
        if self._wake_id:
            GLib.source_remove(self._wake_id)
            self._wake_id = 0
        if self._renderer is not None:
            area.make_current()
            self._renderer.close()
            self._renderer = None

    def _on_resize(self, _area: Gtk.GLArea, width: int, height: int) -> None:
        # Gtk.GLArea 的 FBO 尺寸由 GTK 决定（分数缩放下通常按整数 scale_factor 分配），
        # 不能用 surface.get_scale() 估算，否则右侧/边缘会留黑。
        self._fb_size = (width, height)

    def _on_render(self, area: Gtk.GLArea, _context: Gdk.GLContext) -> bool:
        if self._renderer is None:
            return True
        now = area.get_frame_clock().get_frame_time() / 1_000_000.0
        if self._state.tick(now):
            # 不能在 render 回调里销毁窗口
            GLib.idle_add(self._app.quit)
        fps, dim = self._pacer.evaluate(self._state.phase, now)
        refresh = (self._monitor.get_refresh_rate() / 1000.0 if self._monitor else 0.0) or 60.0
        divisor = self._pacer.divisor(fps, refresh)
        t = self._clock.advance(now, divisor / refresh) - self._start_time

        width, height = self._fb_size
        if width <= 0 or height <= 0:
            scale = area.get_scale_factor()
            width, height = area.get_width() * scale, area.get_height() * scale
        self._renderer.render(width, height, t, self._state.opacity, dim)
        if not self._wake_id:
            self._schedule_wake(divisor, 1.0 / refresh)
        return True

    def _schedule_wake(self, divisor: int, period: float) -> None:
        now = _now()
        _interval, presented = self._area.get_frame_clock().get_refresh_info(int(now * 1e6))
        vblank = presented / 1_000_000.0 if presented else self._start_time
        self._next_wake = self._pacer.next_wake(self._next_wake, vblank, divisor, period)
        if not now < self._next_wake <= now + (divisor + 1) * period:
            self._next_wake = self._pacer.next_wake(now, vblank, divisor, period)
        delay = max(0, math.ceil((self._next_wake - now) * 1000.0))
        self._wake_id = GLib.timeout_add(delay, self._wake, priority=GLib.PRIORITY_HIGH)

    def _wake(self) -> bool:
        self._wake_id = 0
        self._area.queue_render()
        return GLib.SOURCE_REMOVE


class SaverApp(Gtk.Application):
    """展示一次屏保，任意输入后退出进程。"""

    def __init__(self, cfg: Config, duration: float | None = None) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._cfg = cfg
        self._duration = duration
        self._window: SaverWindow | None = None
        self._session = GnomeSession(APP_ID)
        self._notifications = NotificationGuard()
        self.exit_code = 0

    def do_activate(self) -> None:
        if self._window is not None:
            return
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)
        provider = Gtk.CssProvider()
        provider.load_from_string(_CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        if self._cfg.suppress_notifications:
            self._notifications.engage()
        # 展示期间抑制系统熄屏/锁屏，同时避免守护进程在预览上再叠一个窗口
        self._session.inhibit_idle()
        self._window = SaverWindow(self, self._cfg)
        if self._duration is not None:
            GLib.timeout_add(int(self._duration * 1000), self._on_timeout)

    def _on_timeout(self) -> bool:
        self._window.request_dismiss()
        return GLib.SOURCE_REMOVE

    def _on_signal(self) -> bool:
        self.quit()
        return GLib.SOURCE_REMOVE

    def fail(self, message: str) -> None:
        print(f"oled-saver: {message}", file=sys.stderr)
        self.exit_code = 1
        GLib.idle_add(self.quit)

    def do_shutdown(self) -> None:
        self._notifications.release()
        self._session.uninhibit_idle()
        Gtk.Application.do_shutdown(self)


def run_window(cfg: Config, duration: float | None = None) -> int:
    """全屏展示一次；无可用显示环境或 OpenGL 时报错并返回非零。"""
    # GTK 4.22 的 Vulkan 后端在本机 165Hz 全屏直接扫描下会卡死主循环；用户仍可显式覆盖
    os.environ.setdefault("GSK_RENDERER", "gl")
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        print(
            "oled-saver: 无法初始化 GTK 显示后端（请确认 WAYLAND_DISPLAY 已设置）。",
            file=sys.stderr,
        )
        return 1
    app = SaverApp(cfg, duration)
    return app.run([]) or app.exit_code
