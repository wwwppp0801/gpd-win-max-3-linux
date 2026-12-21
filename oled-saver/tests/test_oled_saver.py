"""oled-saver 单元测试（同时兼容 pytest 与 unittest）。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import cairo

from oled_saver.anim import (
    FadeStateMachine,
    FramePacer,
    SaverPhase,
    build_bars,
    build_curves,
    compute_bar_frames,
    compute_comet_frames,
    compute_text_frame,
    estimate_coverage,
    estimate_curve_coverage,
    render_frame_png,
    text_motion,
)
from oled_saver.cli import main as cli_main
from oled_saver.config import Config, config_from_dict, load_config
from oled_saver.gsk_renderer import TextLayoutCache, build_scene_node, count_render_nodes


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


class TestBarsAndCoverage(unittest.TestCase):
    def test_default_bar_geometry_and_coverage(self) -> None:
        cfg = replace(Config(), style="bars")
        bars = build_bars(cfg)
        self.assertEqual(len(bars), 7)
        for b in bars:
            self.assertGreaterEqual(b.height_ratio, 0.014)
            self.assertLessEqual(b.height_ratio, 0.022)
            self.assertGreaterEqual(b.length_ratio, 0.25)
            self.assertLessEqual(b.length_ratio, 0.60)
            self.assertGreaterEqual(b.alpha, 0.70)
            self.assertLessEqual(b.alpha, 0.80)

        cov = estimate_coverage(bars)
        self.assertGreaterEqual(cov, 0.04)
        self.assertLessEqual(cov, 0.08)


class TestCurves(unittest.TestCase):
    def test_random_curves_and_coverage(self) -> None:
        cfg = Config()
        curves = build_curves(cfg)
        self.assertEqual(len(curves), 7)
        for c in curves:
            self.assertGreaterEqual(c.y_base, 0.10)
            self.assertLessEqual(c.y_base, 0.90)
            self.assertGreaterEqual(c.alpha, 0.70)
            self.assertLessEqual(c.alpha, 0.94)
            self.assertGreaterEqual(c.stroke, 0.0017)
            self.assertLessEqual(c.stroke, 0.0039)

        cov = estimate_curve_coverage(curves)
        self.assertGreaterEqual(cov, 0.02)
        self.assertLessEqual(cov, 0.12)

    def test_seed_reproducible_and_varied(self) -> None:
        a = build_curves(replace(Config(), seed=42))
        b = build_curves(replace(Config(), seed=42))
        c = build_curves(replace(Config(), seed=43))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_text_motion_varies_and_stays_on_screen(self) -> None:
        xs = []
        ys = []
        scales = []
        for i in range(240):
            cx, cy, scale = text_motion(i * 0.5)
            self.assertGreaterEqual(cx, 0.0)
            self.assertLessEqual(cx, 1.0)
            self.assertGreaterEqual(cy, 0.0)
            self.assertLessEqual(cy, 1.0)
            self.assertGreaterEqual(scale, 0.55)
            self.assertLessEqual(scale, 1.35)
            xs.append(cx)
            ys.append(cy)
            scales.append(scale)
        self.assertGreater(max(xs) - min(xs), 0.15)
        self.assertGreater(max(ys) - min(ys), 0.18)
        self.assertGreater(max(scales) - min(scales), 0.25)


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


class TestPngRendering(unittest.TestCase):
    def test_dump_frame_png_and_black_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "frame.png"
            rc = cli_main(["--dump-frame", str(out), "--time", "12.5", "--width", "640", "--height", "400"])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists())

            raw = out.read_bytes()
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))

            surface = cairo.ImageSurface.create_from_png(str(out))
            self.assertEqual(surface.get_width(), 640)
            self.assertEqual(surface.get_height(), 400)

            data = bytes(surface.get_data())
            total_pixels = 640 * 400
            black_pixels = 0
            # ARGB32 (little-endian: B, G, R, A)
            for i in range(0, len(data), 4):
                if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 0:
                    black_pixels += 1

            black_ratio = black_pixels / total_pixels
            lit_ratio = 1.0 - black_ratio
            self.assertGreater(black_ratio, 0.85)
            self.assertGreaterEqual(lit_ratio, 0.03)
            self.assertLessEqual(lit_ratio, 0.12)

    def test_render_frame_opacity_zero_is_all_black(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "black.png"
            render_frame_png(out, 160, 100, 5.0, Config(), opacity=0.0)
            surface = cairo.ImageSurface.create_from_png(str(out))
            data = bytes(surface.get_data())
            for i in range(0, len(data), 4):
                self.assertEqual((data[i], data[i + 1], data[i + 2]), (0, 0, 0))


class TestFramePacer(unittest.TestCase):
    def test_phase_fps_and_dim_ramp(self) -> None:
        pacer = FramePacer(fps=120, idle_fps=24, dim_after_seconds=90.0, dim_brightness=0.40)

        # FADING_IN 与 FADING_OUT 始终用高帧率且不调暗
        self.assertEqual(pacer.evaluate(SaverPhase.FADING_IN, 0.5), (120, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 10.0), (120, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 99.9), (120, 1.0))

        # 到达 dim_after_seconds 后切到 idle_fps，并在 5 秒内单调平滑降到 dim_brightness
        fps_at_start, dim0 = pacer.evaluate(SaverPhase.ACTIVE, 100.0)
        self.assertEqual(fps_at_start, 24)
        self.assertAlmostEqual(dim0, 1.0, places=5)

        prev_dim = dim0
        for dt in (1.0, 2.5, 4.0, 5.0, 10.0):
            cur_fps, cur_dim = pacer.evaluate(SaverPhase.ACTIVE, 100.0 + dt)
            self.assertEqual(cur_fps, 24)
            self.assertLessEqual(cur_dim, prev_dim)
            prev_dim = cur_dim
        self.assertAlmostEqual(prev_dim, 0.40, places=5)

        # dismiss（进入 FADING_OUT 或 reset）后恢复高帧率与满亮度
        self.assertEqual(pacer.evaluate(SaverPhase.FADING_OUT, 111.0), (120, 1.0))
        pacer.reset()
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 200.0), (120, 1.0))

    def test_dim_without_fps_drop(self) -> None:
        # idle_fps=0：调暗时仍按自动/原帧率运行，避免低帧率造成卡顿观感
        pacer = FramePacer(fps=0, idle_fps=0, dim_after_seconds=1.0, dim_brightness=0.40)
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 0.0), (0, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 10.0), (0, 0.40))
        draw, fps, dim = pacer.should_render(SaverPhase.ACTIVE, 10.0, 165.0)
        self.assertTrue(draw)
        self.assertEqual(fps, 165)
        self.assertAlmostEqual(dim, 0.40, places=5)

    def test_text_brightness_floor(self) -> None:
        cfg = Config()
        levels = []
        for i in range(400):
            tf = compute_text_frame(1920, 1200, i * 0.137, cfg, 1.0)
            if tf is None:
                continue
            levels.append(tf.alpha / cfg.text_alpha)
        self.assertGreaterEqual(min(levels), 0.40 - 1e-6)
        self.assertLessEqual(max(levels), 1.0 + 1e-6)
        self.assertGreater(max(levels) - min(levels), 0.5)
        # 不应长时间停在 40%：处于下限的采样要很少
        self.assertLess(sum(1 for v in levels if v < 0.45) / len(levels), 0.25)

    def test_dim_disabled_when_zero(self) -> None:
        pacer = FramePacer(fps=120, idle_fps=24, dim_after_seconds=0.0, dim_brightness=0.40)
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 0.0), (120, 1.0))
        self.assertEqual(pacer.evaluate(SaverPhase.ACTIVE, 10000.0), (120, 1.0))

    def test_auto_and_divisor_pacing(self) -> None:
        # fps=0：每个 refresh tick 都提交，165Hz 屏即 165fps
        auto = FramePacer(fps=0, idle_fps=24, dim_after_seconds=0.0)
        for i in range(10):
            draw, fps, _ = auto.should_render(SaverPhase.ACTIVE, 10.0 + i * 0.006, 165.0)
            self.assertTrue(draw)
            self.assertEqual(fps, 165)

        # 显式 120fps 在 165Hz 上按 2 分频，帧间距均匀（82.5→83fps），不做时间戳抖动
        capped = FramePacer(fps=120, idle_fps=24, dim_after_seconds=0.0)
        draws = [
            capped.should_render(SaverPhase.ACTIVE, 10.0 + i * 0.006, 165.0)
            for i in range(10)
        ]
        self.assertEqual(sum(1 for d, _, _ in draws if d), 5)
        self.assertEqual(draws[0][1], 83)
        self.assertTrue(draws[0][0])
        self.assertFalse(draws[1][0])
        self.assertTrue(draws[2][0])

        # 60fps 在 165Hz 上按 3 分频
        slow = FramePacer(fps=60, idle_fps=24, dim_after_seconds=0.0)
        draws = [
            slow.should_render(SaverPhase.ACTIVE, 10.0 + i * 0.006, 165.0)
            for i in range(9)
        ]
        self.assertEqual(sum(1 for d, _, _ in draws if d), 3)
        self.assertEqual(draws[0][1], 55)

        # 调暗后 idle_fps=24 也走分频，保持均匀
        dimmed = FramePacer(fps=0, idle_fps=24, dim_after_seconds=10.0, dim_brightness=0.5)
        dimmed.should_render(SaverPhase.ACTIVE, 0.0, 165.0)
        draw, fps, dim = dimmed.should_render(SaverPhase.ACTIVE, 16.0, 165.0)
        self.assertEqual(fps, 24)
        self.assertAlmostEqual(dim, 0.5, places=5)
        self.assertTrue(draw)


class TestGskScene(unittest.TestCase):
    def test_bezier_and_bars_node_count_bounded(self) -> None:
        cache = TextLayoutCache()
        cfg_bezier = replace(Config(), style="bezier", seed=42)
        node_b = build_scene_node(1920, 1200, 12.5, cfg_bezier, opacity=1.0, text_cache=cache)
        self.assertIsNotNone(node_b)
        count_b = count_render_nodes(node_b)
        self.assertGreater(count_b, 5)
        self.assertLess(count_b, 2000)

        cfg_bars = replace(Config(), style="bars")
        node_bars = build_scene_node(1920, 1200, 12.5, cfg_bars, opacity=0.7, text_cache=cache)
        self.assertIsNotNone(node_bars)
        count_bars = count_render_nodes(node_bars)
        self.assertGreater(count_bars, 5)
        self.assertLess(count_bars, 500)

        # opacity=0 仅输出纯黑背景节点
        node_zero = build_scene_node(1920, 1200, 12.5, cfg_bezier, opacity=0.0, text_cache=cache)
        self.assertEqual(count_render_nodes(node_zero), 1)

    def test_dim_scale_reduces_colors(self) -> None:
        cfg = replace(Config(), seed=42)
        bars_full = compute_bar_frames(1920, 1200, 5.0, cfg, 1.0, dim_scale=1.0)
        bars_dim = compute_bar_frames(1920, 1200, 5.0, cfg, 1.0, dim_scale=0.4)
        self.assertAlmostEqual(bars_dim[0].r, bars_full[0].r * 0.4, places=5)

        comets_full = compute_comet_frames(1920, 1200, 5.0, cfg, 1.0, dim_scale=1.0)
        comets_dim = compute_comet_frames(1920, 1200, 5.0, cfg, 1.0, dim_scale=0.4)
        self.assertAlmostEqual(comets_dim[0].brightness, comets_full[0].brightness * 0.4, places=5)
        self.assertAlmostEqual(comets_dim[0].core_rgb[0], 0.4, places=5)

        tf_full = compute_text_frame(1920, 1200, 5.0, cfg, 1.0, dim_scale=1.0)
        tf_dim = compute_text_frame(1920, 1200, 5.0, cfg, 1.0, dim_scale=0.4)
        self.assertIsNotNone(tf_full)
        self.assertIsNotNone(tf_dim)
        assert tf_full is not None and tf_dim is not None
        self.assertAlmostEqual(tf_dim.core_rgb[2], tf_full.core_rgb[2] * 0.4, places=5)


if __name__ == "__main__":
    unittest.main()
