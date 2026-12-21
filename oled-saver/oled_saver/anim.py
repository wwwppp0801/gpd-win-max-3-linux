"""OLED 动画几何/颜色纯计算、Cairo 离屏绘制、淡入淡出状态机与帧率/省电策略（不依赖 GTK）。"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from enum import Enum
import math
from pathlib import Path
import random
from typing import Iterable

import cairo

from .config import Config


@dataclass(frozen=True)
class BarSpec:
    """单条胶囊彩条的归一化参数（均相对屏幕宽/高）。"""

    length_ratio: float      # 长度占屏宽比例（0.25 - 0.60）
    height_ratio: float      # 高度占屏高比例（0.014 - 0.022）
    y_base: float            # 纵向基准位置（0.0 - 1.0）
    y_amp: float             # 正弦上下浮动幅度（占屏高比例）
    y_freq: float            # 纵向正弦角频率（rad/s）
    y_phase: float           # 纵向初始相位
    x_init: float            # 水平初始位置（0.0 - 1.0）
    x_speed: float           # 水平漂移速度（屏宽/秒，正右负左）
    hue_init: float          # 初始色相（0.0 - 1.0）
    hue_speed: float         # 色相流转速度（周/秒）
    saturation: float        # 饱和度（0.0 - 1.0）
    alpha: float             # 不透明度（0.70 - 0.80）


# 预设 12 组错落分布的参数，按 cfg.bars 取前 N 条，保证视觉均衡、面积稳定
_BAR_PRESETS: tuple[tuple[float, ...], ...] = (
    # len,  h,     y_base, y_amp, y_freq, y_ph,  x_init, x_spd,   hue0, hue_spd, sat,  alpha
    (0.34, 0.016, 0.14,   0.018, 0.24,   0.0,   0.12,   0.024,   0.56, 0.012,   0.74, 0.74),
    (0.52, 0.019, 0.26,   0.022, 0.19,   1.3,   0.58,  -0.019,   0.78, 0.010,   0.70, 0.76),
    (0.28, 0.015, 0.39,   0.016, 0.29,   2.5,   0.30,   0.028,   0.92, 0.014,   0.72, 0.72),
    (0.56, 0.021, 0.51,   0.020, 0.17,   3.7,   0.75,  -0.016,   0.08, 0.011,   0.75, 0.78),
    (0.38, 0.017, 0.63,   0.019, 0.23,   4.9,   0.05,   0.022,   0.38, 0.013,   0.68, 0.75),
    (0.46, 0.018, 0.76,   0.021, 0.21,   0.8,   0.48,  -0.025,   0.62, 0.009,   0.73, 0.74),
    (0.31, 0.015, 0.87,   0.015, 0.27,   2.1,   0.82,   0.020,   0.18, 0.012,   0.71, 0.73),
    (0.40, 0.016, 0.20,   0.016, 0.22,   3.1,   0.22,  -0.021,   0.46, 0.011,   0.70, 0.72),
    (0.33, 0.015, 0.45,   0.017, 0.25,   4.2,   0.66,   0.023,   0.84, 0.013,   0.72, 0.74),
    (0.44, 0.017, 0.70,   0.018, 0.20,   5.4,   0.35,  -0.018,   0.02, 0.010,   0.74, 0.75),
    (0.29, 0.014, 0.32,   0.015, 0.28,   1.7,   0.88,   0.026,   0.28, 0.012,   0.69, 0.72),
    (0.36, 0.016, 0.82,   0.016, 0.23,   2.9,   0.15,  -0.022,   0.68, 0.011,   0.71, 0.74),
)


def build_bars(cfg: Config) -> list[BarSpec]:
    """根据配置生成彩条列表。"""
    count = max(1, min(len(_BAR_PRESETS), cfg.bars))
    return [BarSpec(*_BAR_PRESETS[i]) for i in range(count)]


def estimate_coverage(bars: Iterable[BarSpec], aspect: float = 16.0 / 10.0) -> float:
    """估算彩条总面积占屏幕面积的比例（忽略极小概率重叠）。"""
    total = 0.0
    for b in bars:
        # 胶囊面积 = 矩形部分 + 两端半圆合成的整圆
        # 归一化到屏宽=aspect、屏高=1 的坐标系，总屏面积 = aspect
        w_norm = b.length_ratio * aspect
        h_norm = b.height_ratio
        r = h_norm * 0.5
        rect_w = max(0.0, w_norm - h_norm)
        area = rect_w * h_norm + math.pi * r * r
        total += area / aspect
    return total


_CURVE_ANCHORS = 6


@dataclass(frozen=True)
class CurveSpec:
    """单条贝塞尔曲线的归一化参数（随机生成，随运行种子变化）。"""

    y_base: float
    y_amp: float
    y_freq: float
    y_phase: float
    wave_amp: float
    wave_freq: float
    wave_phase: float
    jitter: tuple[float, ...]
    hue_init: float
    hue_speed: float
    saturation: float
    alpha: float
    stroke: float          # 线宽占屏高比例
    head_phase: float
    head_speed: float
    tail: float            # 彗尾长度（占整条曲线比例）
    breathe_freq: float    # 整体明暗呼吸角频率
    breathe_phase: float


def build_curves(cfg: Config) -> list[CurveSpec]:
    """随机生成一组曲线参数；同一 seed 下可复现，seed=0 使用固定默认种子。"""
    rng = random.Random(int(cfg.seed) if cfg.seed else 0x5EED5EED)
    count = max(1, min(12, cfg.curves))
    curves: list[CurveSpec] = []
    for i in range(count):
        slot = (i + 0.5) / count
        base = slot + rng.uniform(-0.045, 0.045)
        curves.append(
            CurveSpec(
                y_base=min(0.90, max(0.10, base)),
                y_amp=rng.uniform(0.06, 0.16),
                y_freq=rng.uniform(0.55, 1.50),
                y_phase=rng.uniform(0.0, math.tau),
                wave_amp=rng.uniform(0.03, 0.10),
                wave_freq=rng.uniform(0.45, 1.30),
                wave_phase=rng.uniform(0.0, math.tau),
                jitter=tuple(rng.uniform(-0.05, 0.05) for _ in range(_CURVE_ANCHORS)),
                hue_init=rng.random(),
                hue_speed=rng.uniform(0.04, 0.16),
                saturation=rng.uniform(0.78, 0.98),
                alpha=rng.uniform(0.72, 0.92),
                stroke=rng.uniform(0.0018, 0.0038),
                head_phase=rng.random(),
                head_speed=rng.uniform(0.28, 0.62),
                tail=rng.uniform(0.45, 0.75),
                breathe_freq=rng.uniform(0.40, 0.95),
                breathe_phase=rng.uniform(0.0, math.tau),
            )
        )
    return curves


def _curve_points(
    width: int, height: int, ts: float, c: CurveSpec
) -> list[tuple[float, float]]:
    """计算某一时刻曲线经过的锚点坐标（横向略微超出屏幕，避免边缘断开）。"""
    points: list[tuple[float, float]] = []
    for k in range(_CURVE_ANCHORS):
        fx = k / (_CURVE_ANCHORS - 1)
        x = (-0.12 + fx * 1.24 + c.jitter[k]) * width
        y_norm = (
            c.y_base
            + c.y_amp * math.sin(c.y_freq * ts + c.y_phase - k * 0.95)
            + c.wave_amp * math.sin(c.wave_freq * ts + c.wave_phase + k * 1.35)
        )
        y = min(0.97, max(0.03, y_norm)) * height
        points.append((x, y))
    return points


def _catmull_rom_path(cr: cairo.Context, pts: list[tuple[float, float]]) -> None:
    """把锚点转成平滑的三次贝塞尔路径（Catmull-Rom 转 Bezier）。"""
    cr.move_to(*pts[0])
    count = len(pts)
    for i in range(count - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[i + 2] if i + 2 < count else pts[i + 1]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
        cr.curve_to(c1[0], c1[1], c2[0], c2[1], p2[0], p2[1])


def _sample_curve(pts: list[tuple[float, float]], u: float) -> tuple[float, float]:
    """按弧段比例采样曲线上的点（用于移动的光点）。"""
    u = u % 1.0
    segs = len(pts) - 1
    pos = u * segs
    i = min(int(pos), segs - 1)
    f = pos - i
    p0 = pts[i - 1] if i > 0 else pts[i]
    p1 = pts[i]
    p2 = pts[i + 1]
    p3 = pts[i + 2] if i + 2 < len(pts) else pts[i + 1]
    f2 = f * f
    f3 = f2 * f
    x = 0.5 * (
        2 * p1[0]
        + (-p0[0] + p2[0]) * f
        + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * f2
        + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * f3
    )
    y = 0.5 * (
        2 * p1[1]
        + (-p0[1] + p2[1]) * f
        + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * f2
        + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * f3
    )
    return x, y


def estimate_curve_coverage(
    curves: Iterable[CurveSpec], aspect: float = 16.0 / 10.0
) -> float:
    """粗估曲线发光面积占比（含抗锯齿与光晕的保守估算）。"""
    return sum(1.24 * c.stroke * 2.4 for c in curves)


def _draw_capsule(cr: cairo.Context, x: float, y: float, w: float, h: float) -> None:
    """绘制水平胶囊路径，(x, y) 为左上角。"""
    r = min(h * 0.5, w * 0.5)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi * 0.5, math.pi * 0.5)
    cr.arc(x + r, y + r, r, math.pi * 0.5, math.pi * 1.5)
    cr.close_path()


@dataclass(frozen=True)
class BarInstance:
    """单条彩条（含环绕拆分后的可见副本）的渲染参数。"""

    x: float
    y: float
    w: float
    h: float
    r: float
    g: float
    b: float
    alpha: float


@dataclass(frozen=True)
class CometFrame:
    """单条可见彗星在某一时刻的采样与着色参数。"""

    hue: float
    saturation: float
    brightness: float
    base_alpha: float
    line_width: float
    head_x: float
    head_y: float
    head_rgb: tuple[float, float, float]
    core_rgb: tuple[float, float, float]
    runs: list[list[tuple[float, float, float]]]


@dataclass(frozen=True)
class TextFrame:
    """漫游文字在某一时刻的几何与着色参数。"""

    text: str
    cx_ratio: float
    cy_ratio: float
    size: float
    alpha: float
    glow_rgb: tuple[float, float, float]
    core_rgb: tuple[float, float, float]


def compute_bar_frames(
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
    bars: Iterable[BarSpec] | None = None,
) -> list[BarInstance]:
    """计算当前帧所有彩条（含无缝环绕副本）的位置与颜色。"""
    dim = max(0.0, min(1.0, dim_scale))
    val = cfg.brightness * dim
    bar_list = bars if bars is not None else build_bars(cfg)
    result: list[BarInstance] = []
    for b in bar_list:
        bar_w = b.length_ratio * width
        bar_h = b.height_ratio * height

        # 水平漂移并在 [0, width) 周期内无缝环绕
        x_raw = ((b.x_init + b.x_speed * ts) % 1.0) * width
        y_center = (b.y_base + b.y_amp * math.sin(b.y_freq * ts + b.y_phase)) * height
        y_top = max(0.0, min(height - bar_h, y_center - bar_h * 0.5))

        hue = (b.hue_init + b.hue_speed * ts) % 1.0
        r, g, bl = colorsys.hsv_to_rgb(hue, b.saturation, val)
        a = b.alpha * alpha_scale

        offsets = (0.0,)
        if x_raw + bar_w > width:
            offsets = (0.0, -float(width))

        for dx in offsets:
            result.append(BarInstance(x_raw + dx, y_top, bar_w, bar_h, r, g, bl, a))
    return result


def compute_comet_frames(
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
    steps: int = 72,
    curves: Iterable[CurveSpec] | None = None,
) -> list[CometFrame]:
    """计算当前帧所有可见彗星的尾迹采样、彗核位置与颜色。"""
    dim = max(0.0, min(1.0, dim_scale))
    val = min(1.0, cfg.brightness * dim * 1.15)
    head_val = min(1.0, (cfg.brightness + 0.1) * dim * 1.15)
    curve_list = curves if curves is not None else build_curves(cfg)
    frames: list[CometFrame] = []
    for c in curve_list:
        pts = _curve_points(width, height, ts, c)
        head_u = (c.head_phase + c.head_speed * ts) % 1.0
        edge = _smoothstep(0.02, 0.14, head_u) * _smoothstep(0.02, 0.14, 1.0 - head_u)
        breathe = 0.5 + 0.5 * math.sin(c.breathe_freq * ts + c.breathe_phase)
        shimmer = 0.88 + 0.12 * math.sin(6.7 * ts + c.head_phase * 11.0)
        base_alpha = min(
            1.0,
            c.alpha * alpha_scale * (0.12 + 0.88 * breathe) * edge * shimmer * 1.12,
        )
        if base_alpha <= 0.004:
            continue
        lw = max(1.0, c.stroke * height)
        hue = (c.hue_init + c.hue_speed * ts) % 1.0
        runs = _trail_runs(pts, head_u, c.tail, steps=steps)
        hx, hy = _sample_curve(pts, head_u)
        hue2 = (hue + 0.10) % 1.0
        head_rgb = colorsys.hsv_to_rgb(hue2, c.saturation, head_val)
        core_rgb = (dim, dim, dim)
        frames.append(
            CometFrame(
                hue=hue,
                saturation=c.saturation,
                brightness=val,
                base_alpha=base_alpha,
                line_width=lw,
                head_x=hx,
                head_y=hy,
                head_rgb=head_rgb,
                core_rgb=core_rgb,
                runs=runs,
            )
        )
    return frames


def compute_text_frame(
    width: int,
    height: int,
    t: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
) -> TextFrame | None:
    """计算当前帧漫游文字的字号、归一化位置与颜色；不可见时返回 None。"""
    text = cfg.text
    if not text:
        return None
    cx_ratio, cy_ratio, zoom = text_motion(t)
    size = max(12.0, cfg.text_size * height * zoom)
    pulse = 0.5 + 0.5 * math.sin(t * 0.85 + 0.6 * math.sin(t * 0.21))
    intensity = 0.40 + 0.60 * pulse
    a = cfg.text_alpha * alpha_scale * intensity
    if a <= 0.004:
        return None
    dim = max(0.0, min(1.0, dim_scale))
    hue = (0.55 + 0.03 * math.sin(t * 0.06)) % 1.0
    glow_rgb = colorsys.hsv_to_rgb(hue, 0.30, dim)
    core_rgb = (0.92 * dim, 0.97 * dim, 1.0 * dim)
    return TextFrame(
        text=text,
        cx_ratio=cx_ratio,
        cy_ratio=cy_ratio,
        size=size,
        alpha=a,
        glow_rgb=glow_rgb,
        core_rgb=core_rgb,
    )


def _draw_bar_scene(
    cr: cairo.Context,
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
) -> None:
    for inst in compute_bar_frames(width, height, ts, cfg, alpha_scale, dim_scale):
        pat = cairo.LinearGradient(inst.x, inst.y, inst.x + inst.w, inst.y)
        pat.add_color_stop_rgba(0.0, inst.r, inst.g, inst.b, inst.alpha * 0.35)
        pat.add_color_stop_rgba(0.18, inst.r, inst.g, inst.b, inst.alpha)
        pat.add_color_stop_rgba(0.82, inst.r, inst.g, inst.b, inst.alpha)
        pat.add_color_stop_rgba(1.0, inst.r, inst.g, inst.b, inst.alpha * 0.35)
        cr.set_source(pat)
        _draw_capsule(cr, inst.x, inst.y, inst.w, inst.h)
        cr.fill()


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _trail_runs(
    pts: list[tuple[float, float]], head_u: float, tail_len: float, steps: int = 72
) -> list[list[tuple[float, float, float]]]:
    """把彗尾采样成若干连续段（跨过曲线首尾时拆开，避免拉出横线）。"""
    samples: list[tuple[float, float]] = []
    for i in range(steps + 1):
        s = i / steps
        samples.append(((head_u - tail_len * (1.0 - s)) % 1.0, s))
    runs: list[list[tuple[float, float]]] = [[samples[0]]]
    for prev, cur in zip(samples, samples[1:]):
        if cur[0] < prev[0]:
            runs.append([cur])
        else:
            runs[-1].append(cur)
    return [
        [(*_sample_curve(pts, u), s) for u, s in run]
        for run in runs
        if len(run) >= 2
    ]


def _draw_comets(
    cr: cairo.Context,
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
) -> None:
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for comet in compute_comet_frames(width, height, ts, cfg, alpha_scale, dim_scale):
        for width_mul, alpha_mul in ((3.8, 0.12), (1.0, 1.0)):
            for run in comet.runs:
                for (x1, y1, s1), (x2, y2, s2) in zip(run, run[1:]):
                    s = 0.5 * (s1 + s2)
                    h = (comet.hue - 0.10 * (1.0 - s)) % 1.0
                    r, g, b = colorsys.hsv_to_rgb(h, comet.saturation, comet.brightness)
                    a = comet.base_alpha * (s ** 1.7) * alpha_mul
                    if a <= 0.004:
                        continue
                    cr.set_line_width(comet.line_width * width_mul * (0.45 + 0.75 * s))
                    cr.set_source_rgba(r, g, b, a)
                    cr.move_to(x1, y1)
                    cr.line_to(x2, y2)
                    cr.stroke()

        r2, g2, b2 = comet.head_rgb
        for radius, alpha_mult in ((comet.line_width * 8.0, 0.06), (comet.line_width * 3.4, 0.18)):
            cr.new_sub_path()
            cr.arc(comet.head_x, comet.head_y, radius, 0.0, math.tau)
            cr.set_source_rgba(r2, g2, b2, comet.base_alpha * alpha_mult)
            cr.fill()
        cr.new_sub_path()
        cr.arc(comet.head_x, comet.head_y, max(1.4, comet.line_width * 1.5), 0.0, math.tau)
        cr.set_source_rgba(*comet.core_rgb, min(1.0, comet.base_alpha * 1.2))
        cr.fill()


def text_motion(t: float) -> tuple[float, float, float]:
    """返回文字的归一化中心坐标与缩放（缓慢、无突变的漫游）。"""
    scale = 1.0 + 0.22 * math.sin(t * 0.13 + 0.7) + 0.07 * math.sin(t * 0.31 + 1.9)
    cx = 0.5 + 0.12 * math.sin(t * 0.09 + 0.4) + 0.05 * math.sin(t * 0.21 + 2.1)
    cy = 0.5 + 0.14 * math.sin(t * 0.07 + 1.7) + 0.05 * math.sin(t * 0.17 + 0.2)
    return cx, cy, max(0.55, min(1.35, scale))


def _draw_genspark(
    cr: cairo.Context,
    width: int,
    height: int,
    t: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
) -> None:
    tf = compute_text_frame(width, height, t, cfg, alpha_scale, dim_scale)
    if tf is None:
        return
    size = tf.size
    cr.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(size)
    spacing = size * 0.22
    advances = [cr.text_extents(ch).x_advance for ch in tf.text]
    total = sum(advances) + spacing * (len(tf.text) - 1)

    # 保证文字始终完整留在屏幕内
    half_w = total * 0.5 + size * 0.15
    half_h = size * 0.7
    cx = max(half_w, min(width - half_w, width * tf.cx_ratio))
    cy = max(half_h, min(height - half_h, height * tf.cy_ratio))
    x = cx - total * 0.5
    baseline = cy + size * 0.35

    for ch, advance in zip(tf.text, advances):
        cr.move_to(x, baseline)
        cr.text_path(ch)
        x += advance + spacing

    r, g, b = tf.glow_rgb
    cr.set_line_width(size * 0.09)
    cr.set_source_rgba(r, g, b, tf.alpha * 0.16)
    cr.stroke_preserve()
    cr.set_line_width(size * 0.028)
    cr.set_source_rgba(r, g, b, tf.alpha * 0.40)
    cr.stroke_preserve()
    cr.set_source_rgba(*tf.core_rgb, tf.alpha)
    cr.fill()


def _draw_curve_scene(
    cr: cairo.Context,
    width: int,
    height: int,
    ts: float,
    cfg: Config,
    alpha_scale: float,
    dim_scale: float = 1.0,
) -> None:
    _draw_comets(cr, width, height, ts, cfg, alpha_scale, dim_scale)


def draw_bars(
    cr: cairo.Context,
    width: int,
    height: int,
    t: float,
    cfg: Config,
    opacity: float = 1.0,
    dim_scale: float = 1.0,
) -> None:
    """绘制纯黑背景与当前风格的 OLED 动画（曲线或彩条）。"""
    # 纯黑背景（OLED 像素完全关闭）
    cr.set_source_rgb(0.0, 0.0, 0.0)
    cr.paint()

    alpha_scale = max(0.0, min(1.0, opacity))
    if alpha_scale <= 0.0 or width <= 0 or height <= 0:
        return

    ts = t * cfg.speed
    if cfg.style == "bars":
        _draw_bar_scene(cr, width, height, ts, cfg, alpha_scale, dim_scale)
    else:
        _draw_curve_scene(cr, width, height, ts, cfg, alpha_scale, dim_scale)
    _draw_genspark(cr, width, height, t, cfg, alpha_scale, dim_scale)


def render_frame_png(
    output_path: str | Path,
    width: int,
    height: int,
    t: float,
    cfg: Config,
    opacity: float = 1.0,
) -> Path:
    """离屏渲染单帧并保存为 PNG。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    draw_bars(cr, width, height, t, cfg, opacity=opacity)
    surface.write_to_png(str(out))
    return out


class SaverPhase(Enum):
    IDLE = "idle"
    FADING_IN = "fading_in"
    ACTIVE = "active"
    FADING_OUT = "fading_out"


class FadeStateMachine:
    """管理屏保淡入、常驻、淡出与关闭的状态机。"""

    def __init__(self, fade_in_seconds: float = 1.2, fade_out_seconds: float = 0.35) -> None:
        self.fade_in_seconds = max(0.01, fade_in_seconds)
        self.fade_out_seconds = max(0.01, fade_out_seconds)
        self.phase = SaverPhase.IDLE
        self.opacity = 0.0
        self._phase_start = 0.0
        self._fade_out_from = 0.0

    def start(self, now: float) -> bool:
        """从 IDLE 进入淡入；若已在运行则返回 False。"""
        if self.phase != SaverPhase.IDLE:
            return False
        self.phase = SaverPhase.FADING_IN
        self.opacity = 0.0
        self._phase_start = now
        return True

    def request_dismiss(self, now: float) -> bool:
        """请求淡出关闭；若未激活或已在淡出则返回 False。"""
        if self.phase in (SaverPhase.IDLE, SaverPhase.FADING_OUT):
            return False
        self._fade_out_from = self.opacity
        self.phase = SaverPhase.FADING_OUT
        self._phase_start = now
        return True

    def tick(self, now: float) -> bool:
        """推进状态机；当淡出完成回到 IDLE 时返回 True（提示调用方关闭窗口）。"""
        if self.phase == SaverPhase.FADING_IN:
            elapsed = max(0.0, now - self._phase_start)
            progress = min(1.0, elapsed / self.fade_in_seconds)
            # 平滑三次缓出
            self.opacity = 1.0 - (1.0 - progress) ** 3
            if progress >= 1.0:
                self.opacity = 1.0
                self.phase = SaverPhase.ACTIVE
            return False

        if self.phase == SaverPhase.FADING_OUT:
            elapsed = max(0.0, now - self._phase_start)
            progress = min(1.0, elapsed / self.fade_out_seconds)
            self.opacity = self._fade_out_from * (1.0 - progress)
            if progress >= 1.0:
                self.opacity = 0.0
                self.phase = SaverPhase.IDLE
                return True
            return False

        return False


class FramePacer:
    """自适应帧率与到点调暗省电策略（纯逻辑，不依赖 GTK）。"""

    def __init__(
        self,
        fps: int = 0,
        idle_fps: int = 0,
        dim_after_seconds: float = 90.0,
        dim_brightness: float = 0.40,
        dim_ramp_seconds: float = 5.0,
    ) -> None:
        self.fps = max(0, int(fps))
        self.idle_fps = max(0, int(idle_fps))
        if self.fps > 0 and self.idle_fps > 0:
            self.idle_fps = min(self.fps, self.idle_fps)
        self.dim_after_seconds = max(0.0, float(dim_after_seconds))
        self.dim_brightness = max(0.05, min(1.0, float(dim_brightness)))
        self.dim_ramp_seconds = max(0.01, float(dim_ramp_seconds))
        self._active_since: float | None = None
        self._tick_index = 0

    def reset(self) -> None:
        """在 dismiss 或重新启动时重置调暗计时与节流状态。"""
        self._active_since = None
        self._tick_index = 0

    def evaluate(self, phase: SaverPhase, now: float) -> tuple[int, float]:
        """返回当前时刻应使用的 (target_fps, dim_factor)；target_fps 为 0 表示跟随屏幕刷新率。"""
        if phase == SaverPhase.ACTIVE:
            if self._active_since is None:
                self._active_since = now
            if self.dim_after_seconds > 0.0:
                active_elapsed = now - self._active_since
                if active_elapsed >= self.dim_after_seconds:
                    ramp_elapsed = active_elapsed - self.dim_after_seconds
                    progress = min(1.0, max(0.0, ramp_elapsed / self.dim_ramp_seconds))
                    dim_factor = 1.0 + (self.dim_brightness - 1.0) * progress
                    target = self.idle_fps if self.idle_fps > 0 else self.fps
                    return target, dim_factor
            return self.fps, 1.0

        self._active_since = None
        return self.fps, 1.0

    def effective_fps(self, target_fps: int, refresh_fps: float) -> float:
        """把目标帧率映射到屏幕刷新率允许的整数分频档位。"""
        if target_fps <= 0 or target_fps >= refresh_fps - 0.5:
            return refresh_fps
        divisor = max(1, math.ceil(refresh_fps / target_fps))
        return refresh_fps / divisor

    def should_render(
        self, phase: SaverPhase, now: float, refresh_fps: float = 60.0
    ) -> tuple[bool, int, float]:
        """按屏幕刷新率整数分频节流，返回 (是否提交本帧, 实际帧率, dim_factor)。

        目标帧率不低于刷新率（或为 0 自动）时每个 tick 都提交，避免时间戳节流
        在 165Hz 屏上把 120fps 量化成 82fps 这类掉帧与抖动。
        """
        target_fps, dim_factor = self.evaluate(phase, now)
        refresh = float(refresh_fps) if refresh_fps and refresh_fps > 0 else 60.0
        if target_fps <= 0 or target_fps >= refresh - 0.5:
            self._tick_index = 0
            return True, int(round(refresh)), dim_factor
        divisor = max(1, math.ceil(refresh / target_fps))
        draw = self._tick_index % divisor == 0
        self._tick_index += 1
        return draw, int(refresh / divisor + 0.5), dim_factor
