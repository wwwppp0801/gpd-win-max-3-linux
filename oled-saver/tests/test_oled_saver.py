"""oled-saver 单元测试（同时兼容 pytest 与 unittest）。"""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from unittest import mock

import cairo

from oled_saver import daemon as daemon_module
from oled_saver.anim import (
    AnimationClock,
    BarField,
    CometField,
    FadeStateMachine,
    FramePacer,
    SaverPhase,
    compute_text_frame,
    make_lap,
    text_motion,
)
from oled_saver.cli import main as cli_main
from oled_saver.config import Config, config_from_dict, load_config
from oled_saver.gl_renderer import GLError, OffscreenContext, SceneRenderer

ROOT = Path(__file__).resolve().parents[1]


class TestConfig(unittest.TestCase):
    def test_defaults(self) -> None:
        cfg = Config()
        self.assertEqual(cfg.idle_seconds, 120.0)
        self.assertEqual(cfg.style, "bezier")
        self.assertEqual(cfg.curves, 7)
        self.assertEqual(cfg.bars, 7)
        self.assertEqual(cfg.fps, 0)
        self.assertEqual(cfg.idle_fps, 0)
        self.assertEqual(cfg.dim_after_seconds, 90.0)
        self.assertEqual(cfg.dim_brightness, 0.40)
        self.assertGreaterEqual(cfg.speed, 2.0)
        self.assertTrue(cfg.suppress_notifications)
        self.assertEqual(cfg.text, "GENSPARK")
        self.assertGreaterEqual(cfg.fade_in_seconds, 1.0)
        self.assertLessEqual(cfg.fade_in_seconds, 1.5)

    def test_repo_config_matches_defaults(self) -> None:
        repo_config = Path(__file__).resolve().parents[1] / "config.json"
        cfg = load_config(repo_config)
        self.assertEqual(cfg.idle_seconds, 120.0)
        self.assertEqual(cfg, Config())

    def test_clamping_and_invalid_values(self) -> None:
        cfg = config_from_dict(
            {
                "idle_seconds": -5,
                "style": "unknown",
                "curves": 99,
                "bars": 99,
                "fps": 300,
                "idle_fps": 2,
                "dim_after_seconds": -10,
                "dim_brightness": 0.01,
                "brightness": "bad",
                "speed": 0.0,
                "seed": -3,
            }
        )
        self.assertEqual(cfg.idle_seconds, 1.0)
        self.assertEqual(cfg.style, "bezier")
        self.assertEqual(cfg.curves, 12)
        self.assertEqual(cfg.bars, 12)
        self.assertEqual(cfg.fps, 240)
        self.assertEqual(cfg.idle_fps, 5)
        self.assertEqual(cfg.dim_after_seconds, 0.0)
        self.assertEqual(cfg.dim_brightness, 0.05)
        self.assertEqual(cfg.brightness, Config().brightness)
        self.assertEqual(cfg.speed, 0.1)
        self.assertEqual(cfg.seed, 0)

    def test_power_saving_config_clamp_and_legacy_compat(self) -> None:
        # 240fps 合法；idle_fps 上限受 fps 约束
        cfg_hi = config_from_dict({"fps": 240, "idle_fps": 500, "dim_after_seconds": 999999, "dim_brightness": 2.5})
        self.assertEqual(cfg_hi.fps, 240)
        self.assertEqual(cfg_hi.idle_fps, 240)
        self.assertEqual(cfg_hi.dim_after_seconds, 86400.0)
        self.assertEqual(cfg_hi.dim_brightness, 1.0)

        # fps 较低时 idle_fps 自动 clamp 到 fps
        cfg_low = config_from_dict({"fps": 15, "idle_fps": 30})
        self.assertEqual(cfg_low.fps, 15)
        self.assertEqual(cfg_low.idle_fps, 15)

        # fps=0 表示自动跟随刷新率；负数归零，idle_fps 上限放宽到 240
        cfg_auto = config_from_dict({"fps": 0, "idle_fps": 500})
        self.assertEqual(cfg_auto.fps, 0)
        self.assertEqual(cfg_auto.idle_fps, 240)
        cfg_neg = config_from_dict({"fps": -10})
        self.assertEqual(cfg_neg.fps, 0)
        self.assertEqual(cfg_neg.idle_fps, 0)

        # 坏值回退默认
        cfg_bad = config_from_dict(
            {"fps": "oops", "idle_fps": None, "dim_after_seconds": float("nan"), "dim_brightness": "x"}
        )
        self.assertEqual(cfg_bad.fps, Config().fps)
        self.assertEqual(cfg_bad.idle_fps, Config().idle_fps)
        self.assertEqual(cfg_bad.dim_after_seconds, Config().dim_after_seconds)
        self.assertEqual(cfg_bad.dim_brightness, Config().dim_brightness)

        # 旧版 config.json（不含新键）向后兼容
        legacy = config_from_dict({"idle_seconds": 60, "style": "bars", "fps": 60, "bars": 5})
        self.assertEqual(legacy.idle_seconds, 60.0)
        self.assertEqual(legacy.style, "bars")
        self.assertEqual(legacy.fps, 60)
        self.assertEqual(legacy.idle_fps, 0)
        self.assertEqual(legacy.dim_after_seconds, 90.0)
        self.assertEqual(legacy.dim_brightness, 0.40)

    def test_load_from_file_and_corrupt_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            p.write_text(json.dumps({"idle_seconds": 90, "bars": 6}), encoding="utf-8")
            cfg = load_config(p)
            self.assertEqual(cfg.idle_seconds, 90.0)
            self.assertEqual(cfg.bars, 6)

            p.write_text("{not valid json", encoding="utf-8")
            fallback = load_config(p)
            self.assertEqual(fallback, Config())


class TestCometField(unittest.TestCase):
    def test_seed_reproducible_and_varied(self) -> None:
        self.assertEqual(make_lap(42, 1, 3, 7), make_lap(42, 1, 3, 7))
        self.assertNotEqual(make_lap(42, 1, 3, 7), make_lap(43, 1, 3, 7))
        self.assertNotEqual(make_lap(42, 1, 3, 7), make_lap(42, 1, 4, 7))

    def test_lap_changes_only_when_comet_is_offscreen(self) -> None:
        for lap_index in range(50):
            lap = make_lap(7, 2, lap_index, 7)
            tail_end = lap.speed * lap.duration - 0.03 - lap.tail
            self.assertGreater(tail_end, 1.0)

    def test_lanes_cover_screen_over_time(self) -> None:
        """防烧屏：航道随圈数轮换，长期均匀覆盖全屏高度。"""
        bins = [0] * 10
        for lap_index in range(200):
            for i in range(7):
                bins[min(9, int(make_lap(42, i, lap_index, 7).y_base * 10))] += 1
        self.assertGreater(min(bins), 0.4 * max(bins))

    def test_long_run_keeps_time_bounded_and_memory_flat(self) -> None:
        field = CometField(replace(Config(), seed=42))
        self.assertEqual(len(field.params), 7 * 16)
        field.update(0.0)
        tracemalloc.start()
        try:
            for step in range(2000):
                field.update(step * 0.05)
            before = tracemalloc.get_traced_memory()[0]
            for step in range(20000):
                field.update(100.0 + step * 30.0)  # 相当于连续运行数天
            after = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        self.assertLess(after - before, 16 * 1024)
        for tau, lap in zip(field.tau, field.laps):
            self.assertGreaterEqual(tau, 0.0)
            self.assertLessEqual(tau, lap.duration)

    def test_params_uploaded_only_on_lap_change(self) -> None:
        field = CometField(replace(Config(), seed=42))
        field.update(0.0)
        field.dirty = False
        field.update(0.01)
        self.assertFalse(field.dirty)
        field.update(200.0)
        self.assertTrue(field.dirty)


class TestBarField(unittest.TestCase):
    def test_bars_drift_over_whole_height(self) -> None:
        field = BarField(replace(Config(), style="bars"))
        ys = []
        for step in range(600):
            field.update(step * 2.0)
            ys.append(field.params[1])
        self.assertLess(min(ys), 0.1)
        self.assertGreater(max(ys), 0.9)


class TestText(unittest.TestCase):
    def test_motion_covers_wide_area(self) -> None:
        points = [text_motion(i * 1.7) for i in range(4000)]
        xs, ys, scales = zip(*points)
        self.assertGreater(max(xs) - min(xs), 0.45)
        self.assertGreater(max(ys) - min(ys), 0.6)
        self.assertGreater(min(xs), 0.0)
        self.assertLess(max(ys), 1.0)
        self.assertGreater(min(scales), 0.6)
        self.assertLess(max(scales), 1.35)

    def test_brightness_breathes_between_40_and_100_percent(self) -> None:
        cfg = Config()
        levels = [compute_text_frame(i * 0.137, cfg).alpha / cfg.text_alpha for i in range(400)]
        self.assertGreaterEqual(min(levels), 0.40 - 1e-6)
        self.assertLessEqual(max(levels), 1.0 + 1e-6)
        self.assertGreater(max(levels) - min(levels), 0.5)
        self.assertLess(sum(v < 0.45 for v in levels) / len(levels), 0.25)

    def test_disabled(self) -> None:
        self.assertIsNone(compute_text_frame(1.0, replace(Config(), text="")))


class TestFadeStateMachine(unittest.TestCase):
    def test_full_lifecycle(self) -> None:
        sm = FadeStateMachine(fade_in_seconds=1.2, fade_out_seconds=0.4)
        self.assertEqual(sm.phase, SaverPhase.IDLE)
        self.assertTrue(sm.start(10.0))
        self.assertFalse(sm.start(10.1))  # 已启动时忽略重复 start
        self.assertEqual(sm.phase, SaverPhase.FADING_IN)

        self.assertFalse(sm.tick(10.6))
        self.assertGreater(sm.opacity, 0.0)
        self.assertLess(sm.opacity, 1.0)

        self.assertFalse(sm.tick(11.3))
        self.assertEqual(sm.phase, SaverPhase.ACTIVE)
        self.assertEqual(sm.opacity, 1.0)

        self.assertTrue(sm.request_dismiss(15.0))
        self.assertFalse(sm.request_dismiss(15.1))  # 淡出中忽略重复 dismiss
        self.assertEqual(sm.phase, SaverPhase.FADING_OUT)

        self.assertFalse(sm.tick(15.2))
        self.assertGreater(sm.opacity, 0.0)
        self.assertLess(sm.opacity, 1.0)

        done = sm.tick(15.45)
        self.assertTrue(done)
        self.assertEqual(sm.phase, SaverPhase.IDLE)
        self.assertEqual(sm.opacity, 0.0)

    def test_dismiss_during_fade_in(self) -> None:
        sm = FadeStateMachine(fade_in_seconds=1.2, fade_out_seconds=0.4)
        sm.start(0.0)
        sm.tick(0.3)
        mid_opacity = sm.opacity
        self.assertGreater(mid_opacity, 0.0)
        self.assertTrue(sm.request_dismiss(0.3))
        self.assertEqual(sm.phase, SaverPhase.FADING_OUT)
        self.assertFalse(sm.tick(0.5))
        self.assertLess(sm.opacity, mid_opacity)
        self.assertTrue(sm.tick(0.8))
        self.assertEqual(sm.phase, SaverPhase.IDLE)


class TestFramePacer(unittest.TestCase):
    def test_auto_fps_uses_even_divisors(self) -> None:
        pacer = FramePacer()
        for refresh, expected in ((60.0, 1), (120.0, 2), (144.0, 2), (165.02, 2), (240.0, 3)):
            self.assertEqual(pacer.divisor(pacer.fps, refresh), expected)
        self.assertEqual(pacer.divisor(240, 165.02), 1)
        self.assertEqual(pacer.divisor(60, 165.02), 3)
        self.assertEqual(pacer.divisor(60, 60.02), 1)

    def test_wake_is_phase_locked_to_vblank(self) -> None:
        period = 1.0 / 165.02
        for divisor in (1, 2, 3, 7):
            wake = 50.0
            for frame in range(200):
                vblank = 10.0 + (frame // 3) * period  # 呈现反馈滞后且不是每帧更新
                previous, wake = wake, FramePacer.next_wake(wake, vblank, divisor, period)
                self.assertAlmostEqual(((wake - 10.0) / period) % 1.0, 0.2, places=5)
                if frame:
                    self.assertAlmostEqual(wake - previous, divisor * period, places=7)

    def test_dim_ramp_and_idle_fps(self) -> None:
        pacer = FramePacer(fps=120, idle_fps=24, dim_after_seconds=90.0, dim_brightness=0.40)
        self.assertEqual(pacer.evaluate(SaverPhase.FADING_IN, 0.5), (120, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 10.0), (120, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 99.9), (120, 1.0))
        previous = 1.0
        for dt in (0.0, 1.0, 2.5, 4.0, 5.0, 10.0):
            fps, dim = pacer.evaluate(SaverPhase.ACTIVE, 100.0 + dt)
            self.assertEqual(fps, 24)
            self.assertLessEqual(dim, previous)
            previous = dim
        self.assertAlmostEqual(previous, 0.40)
        # 淡出保持调暗后的亮度，不会先闪亮再消失
        self.assertEqual(pacer.evaluate(SaverPhase.FADING_OUT, 111.0), (120, 0.40))

    def test_dim_disabled_when_zero(self) -> None:
        pacer = FramePacer(dim_after_seconds=0.0)
        pacer.evaluate(SaverPhase.ACTIVE, 0.0)
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 10000.0)[1], 1.0)


class TestAnimationClock(unittest.TestCase):
    def test_smooths_jitter_and_tracks_real_time(self) -> None:
        clock = AnimationClock(0.0)
        step = 0.012
        times = [clock.advance((i + 1) * step + (0.003 if i % 2 else -0.003), step)
                 for i in range(500)]
        deltas = [b - a for a, b in zip(times, times[1:])]
        self.assertLess(max(deltas) - min(deltas), 0.001)
        self.assertAlmostEqual(times[-1], 500 * step, delta=0.004)

    def test_resyncs_after_stall(self) -> None:
        clock = AnimationClock(0.0)
        self.assertEqual(clock.advance(30.0, 0.012), 30.0)


class TestShaderRendering(unittest.TestCase):
    """用真实着色器离屏渲染并检查像素（无 GPU 时由 Mesa llvmpipe 执行）。"""

    WIDTH, HEIGHT = 960, 600

    def setUp(self) -> None:
        try:
            self.context = OffscreenContext(self.WIDTH, self.HEIGHT)
        except GLError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.context.close)

    def frame(self, cfg: Config, t: float, opacity: float = 1.0, dim: float = 1.0) -> bytes:
        renderer = SceneRenderer(cfg)
        renderer.render(self.WIDTH, self.HEIGHT, t, opacity, dim)
        data = self.context.read_rgba()
        renderer.close()
        return bytes(data)

    @staticmethod
    def lit_ratio(data: bytes) -> float:
        rgb = zip(data[0::4], data[1::4], data[2::4])
        return sum(1 for p in rgb if any(p)) / (len(data) // 4)

    def test_low_duty_cycle_on_true_black(self) -> None:
        for style in ("bezier", "bars"):
            cfg = replace(Config(), style=style, seed=42)
            for t in (2.0, 12.5, 61.0):
                with self.subTest(style=style, t=t):
                    ratio = self.lit_ratio(self.frame(cfg, t))
                    self.assertGreater(ratio, 0.005)
                    self.assertLess(ratio, 0.12)

    def test_opacity_zero_is_all_black(self) -> None:
        self.assertEqual(self.lit_ratio(self.frame(Config(), 5.0, opacity=0.0)), 0.0)

    def test_dim_reduces_light(self) -> None:
        cfg = replace(Config(), seed=42)
        full, dimmed = self.frame(cfg, 12.5), self.frame(cfg, 12.5, dim=0.4)

        def light(data: bytes) -> int:
            return sum(data[0::4]) + sum(data[1::4]) + sum(data[2::4])

        self.assertLess(light(dimmed), 0.5 * light(full))
        self.assertGreater(light(dimmed), 0.2 * light(full))

    def test_long_text_fits_on_screen(self) -> None:
        cfg = replace(Config(), text="W" * 40, text_size=0.2, brightness=0.0)
        data = self.frame(cfg, 3.0)
        for x in (0, self.WIDTH - 1):
            column = data[x * 4::self.WIDTH * 4]
            self.assertEqual(max(column), 0)


class TestCli(unittest.TestCase):
    def test_dump_frame(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "frame.png"
            args = ["--dump-frame", str(out), "--time", "12.5", "--width", "640", "--height", "400"]
            if cli_main(args) != 0:
                self.skipTest("没有可用的 EGL surfaceless 渲染环境")
            surface = cairo.ImageSurface.create_from_png(str(out))
            self.assertEqual((surface.get_width(), surface.get_height()), (640, 400))

    def test_daemon_does_not_load_graphics_stack(self) -> None:
        """常驻进程必须保持轻量：不得间接引入 GTK / OpenGL / cairo。"""
        code = (
            "import sys, oled_saver.cli, oled_saver.daemon; from gi.repository import Gio;"
            "bad = [m for m in ('gi.repository.Gtk', 'gi.repository.Gdk', 'cairo',"
            " 'oled_saver.gl_renderer') if m in sys.modules]; sys.exit(repr(bad) if bad else 0)"
        )
        subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT)


class TestDaemon(unittest.TestCase):
    def setUp(self) -> None:
        self.daemon = daemon_module.Daemon(replace(Config(), idle_seconds=120.0), [])
        self.daemon._session = mock.Mock()
        self.daemon._show = mock.Mock()
        self.daemon._schedule = mock.Mock()

    def test_sleeps_until_threshold(self) -> None:
        self.daemon._session.get_idletime.return_value = 20.0
        self.daemon._check()
        self.assertAlmostEqual(self.daemon._schedule.call_args.args[0], 100.05)
        self.daemon._show.assert_not_called()

    def test_shows_when_idle(self) -> None:
        self.daemon._session.get_idletime.return_value = 121.0
        self.daemon._session.is_idle_inhibited.return_value = False
        self.daemon._check()
        self.daemon._show.assert_called_once_with()

    def test_respects_inhibitors(self) -> None:
        self.daemon._session.get_idletime.return_value = 500.0
        self.daemon._session.is_idle_inhibited.return_value = True
        self.daemon._check()
        self.daemon._show.assert_not_called()
        self.daemon._schedule.assert_called_once()

    def test_child_failure_backs_off(self) -> None:
        for ok, minimum, maximum in ((True, 0.0, 1.0), (False, 30.0, 120.0)):
            child = mock.Mock()
            child.get_successful.return_value = ok
            self.daemon._on_child_exit(child, mock.Mock())
            delay = self.daemon._schedule.call_args.args[0]
            self.assertTrue(minimum <= delay <= maximum)


class TestInstaller(unittest.TestCase):
    def run_install(self, home: str, *args: str) -> str:
        env = {"HOME": home, "PATH": os.environ["PATH"]}
        return subprocess.run(
            [str(ROOT / "install.sh"), *args], env=env, check=True, capture_output=True, text=True
        ).stdout

    @staticmethod
    def tree(home: str) -> dict[str, bytes]:
        return {
            str(p.relative_to(home)): p.read_bytes()
            for p in Path(home).rglob("*") if p.is_file()
        }

    @unittest.skipIf(os.geteuid() == 0, "install.sh 拒绝以 root 运行")
    def test_dry_run_install_twice_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            self.run_install(home, "--dry-run")
            self.assertEqual(self.tree(home), {})

            self.run_install(home)
            first = self.tree(home)
            self.assertIn(".local/share/oled-saver/oled_saver/gl_renderer.py", first)
            self.assertFalse([p for p in first if "__pycache__" in p])
            config = Path(home) / ".config/oled-saver/config.json"
            config.write_text('{"idle_seconds": 60}', encoding="utf-8")
            self.run_install(home)
            second = self.tree(home)
            self.assertEqual(second.pop(".config/oled-saver/config.json"), b'{"idle_seconds": 60}')
            first.pop(".config/oled-saver/config.json")
            self.assertEqual(first, second)

            self.run_install(home, "--uninstall")
            self.assertEqual(set(self.tree(home)), {".config/oled-saver/config.json"})


if __name__ == "__main__":
    unittest.main()
