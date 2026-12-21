"""GTK4 全屏纯黑窗口与守护进程应用。"""

from __future__ import annotations

import math
import os
import signal
import sys
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID
from .anim import FadeStateMachine, FramePacer, build_bars, build_curves
from .config import Config
from .gsk_renderer import TextLayoutCache, Textures, snapshot_scene
from .idle import GnomeSessionHelper


_CSS = b"""
window {
    background-color: #000000;
}
"""


def _now() -> float:
    """单调时钟（秒），与 Gdk.FrameClock.get_frame_time() 同一时基。"""
    return GLib.get_monotonic_time() / 1_000_000.0


def _make_invisible_cursor() -> Gdk.Cursor | None:
    """创建 1x1 透明光标（Wayland 下隐藏鼠标指针）。"""
    try:
        transparent_pixel = GLib.Bytes.new(bytes([0, 0, 0, 0]))
        texture = Gdk.MemoryTexture.new(
            1, 1, Gdk.MemoryFormat.R8G8B8A8, transparent_pixel, 4
        )
        return Gdk.Cursor.new_from_texture(texture, 0, 0, None)
    except Exception:
        return None


class SaverCanvas(Gtk.Widget):
    """基于 GTK4 GSK 场景图的 GPU 渲染画布（零整屏 CPU 光栅化与内存拷贝）。"""

    def __init__(self, cfg: Config) -> None:
        super().__init__()
        self._cfg = cfg
        self._bars = build_bars(cfg)
        self._curves = build_curves(cfg)
        self._text_cache = TextLayoutCache()
        self._textures = Textures()
        self._elapsed = 0.0
        self._opacity = 0.0
        self._dim_factor = 1.0
        self.set_hexpand(True)
        self.set_vexpand(True)

    def set_frame_state(self, elapsed: float, opacity: float, dim_factor: float) -> None:
        self._elapsed = elapsed
        self._opacity = opacity
        self._dim_factor = dim_factor
        self.queue_draw()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return
        snapshot_scene(
            snapshot,
            width,
            height,
            self._elapsed,
            self._cfg,
            opacity=self._opacity,
            dim_factor=self._dim_factor,
            text_cache=self._text_cache,
            textures=self._textures,
            bars=self._bars,
            curves=self._curves,
        )


class SaverWindow(Gtk.ApplicationWindow):
    """无边框纯黑全屏动画窗口。"""

    def __init__(
        self,
        app: Gtk.Application,
        cfg: Config,
        on_finished: Callable[[], None],
    ) -> None:
        super().__init__(application=app, title="oled-saver")
        self._cfg = cfg
        self._on_finished = on_finished
        self._finished_called = False
        self._start_time = _now()
        self._state = FadeStateMachine(
            fade_in_seconds=cfg.fade_in_seconds,
            fade_out_seconds=cfg.fade_out_seconds,
        )
        self._state.start(self._start_time)
        self._pacer = FramePacer(
            fps=cfg.fps,
            idle_fps=cfg.idle_fps,
            dim_after_seconds=cfg.dim_after_seconds,
            dim_brightness=cfg.dim_brightness,
        )
        self._pointer_origin: tuple[float, float] | None = None
        self._tick_callback_id: int | None = None
        self._last_draw_wall = 0.0

        self.set_decorated(False)
        self.set_resizable(True)
        self.set_focusable(True)

        cursor = _make_invisible_cursor()
        if cursor is not None:
            self.set_cursor(cursor)

        self._canvas = SaverCanvas(cfg)
        self.set_child(self._canvas)

        self._install_input_controllers()
        self.connect("close-request", self._on_close_request)

        self._tick_callback_id = self._canvas.add_tick_callback(self._on_frame_tick)

        self.fullscreen()
        self.present()

    def _install_input_controllers(self) -> None:
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", lambda *_args: self.request_dismiss() or True)
        self.add_controller(key_ctrl)

        click_ctrl = Gtk.GestureClick()
        click_ctrl.set_button(0)  # 任意鼠标键或触摸点击
        click_ctrl.connect("pressed", lambda *_args: self.request_dismiss())
        self.add_controller(click_ctrl)

        scroll_ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_ctrl.connect("scroll", lambda *_args: self.request_dismiss() or True)
        self.add_controller(scroll_ctrl)

        motion_ctrl = Gtk.EventControllerMotion()
        motion_ctrl.connect("motion", self._on_motion)
        self.add_controller(motion_ctrl)

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if self._pointer_origin is None:
            self._pointer_origin = (x, y)
            return
        dx = x - self._pointer_origin[0]
        dy = y - self._pointer_origin[1]
        if math.hypot(dx, dy) >= self._cfg.motion_threshold:
            self.request_dismiss()

    def request_dismiss(self) -> None:
        if self._state.request_dismiss(_now()):
            self._pacer.reset()

    def _on_frame_tick(self, _widget: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
        wall = _now()
        # 兜底：即使 compositor 帧时钟异常空转，也不超过 300fps 空烧 CPU
        if wall - self._last_draw_wall < 1.0 / 300.0:
            return GLib.SOURCE_CONTINUE
        self._last_draw_wall = wall

        now = frame_clock.get_frame_time() / 1_000_000.0
        done = self._state.tick(now)
        if done:
            self._canvas.set_frame_state(now - self._start_time, 0.0, 1.0)
            self._tick_callback_id = None
            self._finish()
            return GLib.SOURCE_REMOVE

        refresh_fps = frame_clock.get_fps() or 60.0
        should_draw, _target_fps, dim_factor = self._pacer.should_render(
            self._state.phase, now, refresh_fps
        )
        if should_draw:
            self._canvas.set_frame_state(
                now - self._start_time, self._state.opacity, dim_factor
            )
        return GLib.SOURCE_CONTINUE

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self._cleanup_tick()
        self._notify_finished()
        return False

    def _cleanup_tick(self) -> None:
        if self._tick_callback_id is not None:
            self._canvas.remove_tick_callback(self._tick_callback_id)
            self._tick_callback_id = None

    def _notify_finished(self) -> None:
        if not self._finished_called:
            self._finished_called = True
            self._on_finished()

    def _finish(self) -> None:
        self._cleanup_tick()
        self._notify_finished()
        self.close()


class OledSaverApp(Gtk.Application):
    """单实例 GTK4 应用：支持 daemon / preview / smoke 三种模式。"""

    def __init__(self, cfg: Config, mode: str = "daemon") -> None:
        flags = Gio.ApplicationFlags.DEFAULT_FLAGS
        if mode in ("preview", "smoke"):
            # 预览与冒烟允许在守护进程已运行时独立启动
            flags = Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self._cfg = cfg
        self._mode = mode
        self._window: SaverWindow | None = None
        self._session = GnomeSessionHelper(APP_ID)
        self._css_loaded = False
        self._held = False
        self._notif_settings: Gio.Settings | None = None
        self._saved_banners: bool | None = None
        self._idle_timer_id: int | None = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        self._load_css()
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_signal)

    def _load_css(self) -> None:
        if self._css_loaded:
            return
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._css_loaded = True

    def do_activate(self) -> None:
        if self._mode == "preview":
            # 预览也持有 idle inhibit，避免守护进程在预览 120 秒后另开一个全屏窗口
            self._show_window(use_inhibit=True)
            return

        if self._mode == "smoke":
            self._show_window(use_inhibit=False)
            GLib.timeout_add(1500, self._smoke_timeout)
            return

        # daemon 模式：保持常驻并轮询 Mutter 的空闲时间
        if not self._held:
            self.hold()
            self._held = True
        self._start_idle_poll()

    def _smoke_timeout(self) -> bool:
        if self._window is not None:
            self._window.request_dismiss()
        else:
            self.quit()
        return False

    def _start_idle_poll(self) -> None:
        if self._idle_timer_id is None:
            self._idle_timer_id = GLib.timeout_add_seconds(1, self._check_idle)

    def _check_idle(self) -> bool:
        if self._window is not None:
            return True
        try:
            idle = self._session.get_idletime()
        except GLib.Error as exc:
            print(f"oled-saver: 读取空闲时间失败: {exc}", file=sys.stderr)
            return True
        if idle < self._cfg.idle_seconds:
            return True
        if self._session.is_idle_inhibited():
            # 其它程序（如视频播放器）已抑制空闲，跳过本轮
            return True
        self._show_window(use_inhibit=True)
        return True

    def _show_window(self, use_inhibit: bool) -> None:
        if self._window is not None:
            return
        if self._cfg.suppress_notifications:
            self._suppress_notifications()
        if use_inhibit:
            self._session.inhibit_idle("oled-saver")
        self._window = SaverWindow(self, self._cfg, on_finished=self._on_window_finished)

    def _suppress_notifications(self) -> None:
        """屏保展示期间临时打开勿扰模式，退出时恢复原值。"""
        if self._notif_settings is not None:
            return
        try:
            settings = Gio.Settings.new("org.gnome.desktop.notifications")
            self._saved_banners = settings.get_boolean("show-banners")
            if self._saved_banners:
                settings.set_boolean("show-banners", False)
            self._notif_settings = settings
        except Exception as exc:  # noqa: BLE001
            print(f"oled-saver: 设置勿扰模式失败: {exc}", file=sys.stderr)

    def _restore_notifications(self) -> None:
        if self._notif_settings is None:
            return
        try:
            if self._saved_banners is not None:
                self._notif_settings.set_boolean("show-banners", self._saved_banners)
        except Exception as exc:  # noqa: BLE001
            print(f"oled-saver: 恢复通知设置失败: {exc}", file=sys.stderr)
        finally:
            self._notif_settings = None
            self._saved_banners = None

    def _on_window_finished(self) -> None:
        self._window = None
        self._restore_notifications()
        if self._mode == "daemon":
            self._session.uninhibit_idle()
        else:
            self.quit()

    def _on_signal(self) -> bool:
        self.quit()
        return False

    def do_shutdown(self) -> None:
        if self._idle_timer_id is not None:
            GLib.source_remove(self._idle_timer_id)
            self._idle_timer_id = None
        self._restore_notifications()
        self._session.close()
        if self._held:
            self.release()
            self._held = False
        Gtk.Application.do_shutdown(self)


def run_gui(cfg: Config, mode: str) -> int:
    """启动 GTK4 应用；无可用显示环境时优雅报错返回非零。"""
    # GTK 4.22 默认的 Vulkan 后端在 165Hz 全屏+直接扫描下会卡死主循环（swapchain 失配），
    # 强制使用成熟的 GL/ngl 渲染后端；用户仍可用 GSK_RENDERER 显式覆盖。
    os.environ.setdefault("GSK_RENDERER", "gl")
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        print(
            "oled-saver: 无法初始化 GTK 显示后端（请确认 WAYLAND_DISPLAY / DISPLAY / GDK_BACKEND 已设置）。",
            file=sys.stderr,
        )
        return 1
    app = OledSaverApp(cfg, mode=mode)
    return app.run([])
