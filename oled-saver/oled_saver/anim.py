"""场景参数、淡入淡出状态机与帧率策略（纯逻辑，不依赖 GTK / OpenGL）。

逐顶点、逐像素的计算都在着色器里（见 gl_renderer.py），这里每帧只产出几十个浮点数。
"""

from __future__ import annotations

from array import array
import colorsys
from dataclasses import dataclass
from enum import Enum
import math
import random

from .config import Config

MAX_SHAPES = 12
DUST_LIFE = 2.4            # 星尘最长寿命（场景秒），与着色器共用
_GOLDEN = 0.6180339887498949
_DEFAULT_SEED = 0x5EED5EED


@dataclass(frozen=True)
class CometLap:
    """一颗彗星单次横穿屏幕的参数；完全离屏后才换下一组，因此切换不可见。"""

    y_base: float       # 航道中心（占屏高）
    amp1: float         # 主波振幅（占屏高）
    k1: float           # 主波空间频率（rad / 屏宽）
    w1: float           # 主波时间频率（rad / s）
    phase1: float
    amp2: float
    k2: float
    w2: float
    phase2: float
    direction: float    # 1 向右，-1 向左
    tail: float         # 彗尾长度（屏宽）
    stroke: float       # 彗核半径（占屏高）
    hue: float
    saturation: float
    alpha: float
    speed: float        # 屏宽 / s

    @property
    def duration(self) -> float:
        """彗尾与星尘都完全消失所需的时间。"""
        return (1.1 + self.tail) / self.speed + DUST_LIFE


def make_lap(seed: int, index: int, lap: int, count: int) -> CometLap:
    """生成第 index 颗彗星第 lap 圈的参数；同一 seed 可复现。"""
    rng = random.Random((seed or _DEFAULT_SEED) * 1_000_003 + index * 8191 + lap)
    # 同一圈内各彗星按槽位错开，圈与圈之间按黄金分割平移：长期看均匀覆盖全屏，避免固定航道
    lane = ((index + 0.5) / count + lap * _GOLDEN + rng.uniform(-0.03, 0.03)) % 1.0
    depth = rng.random()  # 0 远（细、慢、暗）→ 1 近（粗、快、亮）
    # 色相以缓慢轮转的主色为中心取邻近色，少量取互补色点缀
    hue = 0.56 + lap * 0.045 + rng.uniform(-0.11, 0.11)
    if rng.random() < 0.24:
        hue += 0.44
    return CometLap(
        y_base=0.02 + 0.96 * lane,
        amp1=rng.uniform(0.05, 0.13),
        k1=rng.uniform(3.2, 6.0),
        w1=rng.uniform(-0.22, 0.22),
        phase1=rng.uniform(0.0, math.tau),
        amp2=rng.uniform(0.012, 0.035),
        k2=rng.uniform(8.0, 13.0),
        w2=rng.uniform(-0.35, 0.35),
        phase2=rng.uniform(0.0, math.tau),
        direction=1.0 if rng.random() < 0.62 else -1.0,
        tail=rng.uniform(0.42, 0.72),
        stroke=0.0011 + 0.0013 * depth,
        hue=hue % 1.0,
        saturation=rng.uniform(0.62, 0.86),
        alpha=0.62 + 0.38 * depth,
        speed=0.065 + 0.055 * depth + rng.uniform(0.0, 0.015),
    )


class CometField:
    """维护所有彗星的当前圈，并把它们打包成着色器 uniform 数组。

    每颗彗星只保留当前一圈，传给着色器的是圈内时间：运行多久都不会累积内存，
    也不会因 float32 精度下降而抖动。
    """

    def __init__(self, cfg: Config) -> None:
        self._seed = cfg.seed
        self.count = max(1, min(MAX_SHAPES, cfg.curves))
        self.laps: list[CometLap] = []
        self._lap_index = [0] * self.count
        self._lap_start: list[float] = []
        self.params = array("f", bytes(4 * 16 * self.count))
        self.tau = array("f", bytes(4 * self.count))
        self.dirty = True
        for i in range(self.count):
            lap = make_lap(self._seed, i, 0, self.count)
            self.laps.append(lap)
            self._pack(i)
            # 开场时把彗星均匀错开在各自航程上，避免一起出发
            offset = ((i * _GOLDEN + 0.18) % 1.0) * 0.8
            self._lap_start.append(-offset * lap.duration)

    def _pack(self, i: int) -> None:
        c = self.laps[i]
        self.params[i * 16:(i + 1) * 16] = array(
            "f",
            (
                c.y_base, c.amp1, c.k1, c.w1,
                c.phase1, c.amp2, c.k2, c.w2,
                c.phase2, c.direction, c.tail, c.stroke,
                c.hue, c.saturation, c.alpha, c.speed,
            ),
        )
        self.dirty = True

    def update(self, ts: float) -> None:
        """推进到场景时间 ts；params 有变化时置 dirty。"""
        for i in range(self.count):
            elapsed = ts - self._lap_start[i]
            duration = self.laps[i].duration
            while elapsed >= duration:
                elapsed -= duration
                self._lap_start[i] = ts - elapsed
                self._lap_index[i] += 1
                self.laps[i] = make_lap(self._seed, i, self._lap_index[i], self.count)
                duration = self.laps[i].duration
                self._pack(i)
            self.tau[i] = elapsed


# 长（屏宽）、高（屏高）、y 基准、y 振幅、y 角频率、y 相位、初始 x、漂移速度、色相、色相速度、饱和度、不透明度
_BAR_PRESETS: tuple[tuple[float, ...], ...] = (
    (0.34, 0.016, 0.14, 0.018, 0.24, 0.0, 0.12, 0.024, 0.56, 0.012, 0.74, 0.74),
    (0.52, 0.019, 0.26, 0.022, 0.19, 1.3, 0.58, -0.019, 0.78, 0.010, 0.70, 0.76),
    (0.28, 0.015, 0.39, 0.016, 0.29, 2.5, 0.30, 0.028, 0.92, 0.014, 0.72, 0.72),
    (0.56, 0.021, 0.51, 0.020, 0.17, 3.7, 0.75, -0.016, 0.08, 0.011, 0.75, 0.78),
    (0.38, 0.017, 0.63, 0.019, 0.23, 4.9, 0.05, 0.022, 0.38, 0.013, 0.68, 0.75),
    (0.46, 0.018, 0.76, 0.021, 0.21, 0.8, 0.48, -0.025, 0.62, 0.009, 0.73, 0.74),
    (0.31, 0.015, 0.87, 0.015, 0.27, 2.1, 0.82, 0.020, 0.18, 0.012, 0.71, 0.73),
    (0.40, 0.016, 0.20, 0.016, 0.22, 3.1, 0.22, -0.021, 0.46, 0.011, 0.70, 0.72),
    (0.33, 0.015, 0.45, 0.017, 0.25, 4.2, 0.66, 0.023, 0.84, 0.013, 0.72, 0.74),
    (0.44, 0.017, 0.70, 0.018, 0.20, 5.4, 0.35, -0.018, 0.02, 0.010, 0.74, 0.75),
    (0.29, 0.014, 0.32, 0.015, 0.28, 1.7, 0.88, 0.026, 0.28, 0.012, 0.69, 0.72),
    (0.36, 0.016, 0.82, 0.016, 0.23, 2.9, 0.15, -0.022, 0.68, 0.011, 0.71, 0.74),
)


class BarField:
    """胶囊彩条：每条打包为 (x, y, w, h) + (r, g, b, alpha)。"""

    def __init__(self, cfg: Config) -> None:
        self.count = max(1, min(MAX_SHAPES, cfg.bars))
        self.params = array("f", bytes(4 * 8 * self.count))

    def update(self, ts: float) -> None:
        # 整体每几分钟缓慢上下游走，避免每条彩条长期停在固定的水平带上
        drift = ts * 0.0021
        for i in range(self.count):
            (length, height, y_base, y_amp, y_freq, y_phase,
             x0, x_speed, hue0, hue_speed, sat, alpha) = _BAR_PRESETS[i]
            # 周期取 1+length，整条完全离屏后才从另一侧进入
            span = 1.0 + length
            x = (x0 + x_speed * ts) % span - length
            y = (y_base + drift) % 1.1 - 0.05
            y += y_amp * math.sin(y_freq * ts + y_phase)
            # 在上下边缘外回绕，回绕前后淡出
            edge = _smoothstep(-0.05, 0.02, y) * _smoothstep(-0.05, 0.02, 1.0 - y)
            r, g, b = colorsys.hsv_to_rgb((hue0 + hue_speed * ts) % 1.0, sat, 1.0)
            self.params[i * 8:(i + 1) * 8] = array(
                "f", (x, y - height * 0.5, length, height, r, g, b, alpha * edge)
            )


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


@dataclass(frozen=True)
class TextFrame:
    """漫游文字在某一时刻的几何与着色参数。"""

    cx: float
    cy: float
    scale: float
    alpha: float
    sweep: float    # 流光中心位置（文字宽度归一化，区间外表示不可见）
    tint: float     # 0 冰蓝 → 1 淡紫


def text_motion(t: float) -> tuple[float, float, float]:
    """文字的归一化中心与缩放：快慢两组不可公度的正弦叠加，长期均匀覆盖更大区域。"""
    scale = 1.0 + 0.20 * math.sin(t * 0.13 + 0.7) + 0.06 * math.sin(t * 0.31 + 1.9)
    cx = 0.5 + 0.17 * math.sin(t * 0.0231 + 0.4) + 0.10 * math.sin(t * 0.0613 + 2.1)
    cy = 0.5 + 0.26 * math.sin(t * 0.0177 + 1.7) + 0.12 * math.sin(t * 0.0471 + 0.2)
    return cx, cy, scale


def compute_text_frame(t: float, cfg: Config) -> TextFrame | None:
    if not cfg.text or cfg.text_alpha <= 0.0:
        return None
    cx, cy, scale = text_motion(t)
    # 亮度在 40%–100% 间连续呼吸
    pulse = 0.5 + 0.5 * math.sin(t * 0.85 + 0.6 * math.sin(t * 0.21))
    return TextFrame(
        cx=cx,
        cy=cy,
        scale=scale,
        alpha=cfg.text_alpha * (0.40 + 0.60 * pulse),
        sweep=(t % 11.0) / 11.0 * 3.2 - 0.8,
        tint=0.5 + 0.5 * math.sin(t * 0.05),
    )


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
    """刷新率整数分频 + 到点调暗策略。

    只为需要出帧的刷新周期唤醒一次，其余刷新周期进程完全休眠。
    """

    AUTO_FPS = 90  # fps=0 时的上限：165Hz→82.5、144Hz→72、120Hz→60、60Hz→60

    def __init__(
        self,
        fps: int = 0,
        idle_fps: int = 0,
        dim_after_seconds: float = 90.0,
        dim_brightness: float = 0.40,
        dim_ramp_seconds: float = 5.0,
    ) -> None:
        self.fps = fps if fps > 0 else self.AUTO_FPS
        self.idle_fps = min(self.fps, idle_fps) if idle_fps > 0 else self.fps
        self.dim_after_seconds = max(0.0, float(dim_after_seconds))
        self.dim_brightness = max(0.05, min(1.0, float(dim_brightness)))
        self.dim_ramp_seconds = max(0.01, float(dim_ramp_seconds))
        self._active_since: float | None = None

    def evaluate(self, phase: SaverPhase, now: float) -> tuple[int, float]:
        """返回 (目标帧率上限, 亮度系数)；淡出时保持当前亮度，避免退出瞬间闪亮。"""
        if phase not in (SaverPhase.ACTIVE, SaverPhase.FADING_OUT):
            self._active_since = None
            return self.fps, 1.0
        if self._active_since is None:
            self._active_since = now
        elapsed = now - self._active_since - self.dim_after_seconds
        if self.dim_after_seconds <= 0.0 or elapsed < 0.0:
            return self.fps, 1.0
        progress = min(1.0, elapsed / self.dim_ramp_seconds)
        factor = 1.0 + (self.dim_brightness - 1.0) * progress
        return (self.idle_fps if phase == SaverPhase.ACTIVE else self.fps), factor

    @staticmethod
    def divisor(target_fps: float, refresh_fps: float) -> int:
        """不超过目标帧率的最小整数分频，保证帧间距均匀。"""
        if target_fps <= 0:
            return 1
        return max(1, math.ceil((refresh_fps - 0.5) / target_fps))

    @staticmethod
    def next_wake(last_wake: float, vblank: float, divisor: int, period: float) -> float:
        """下一次唤醒时刻：锁定在 vblank 之后 0.2 个周期，与上次恰好相隔 divisor 个周期。

        GTK 帧时钟空闲后被唤醒会立即绘制而不等待 vblank，用相对延时会与刷新拍频、
        造成长短帧交替，因此必须以合成器反馈的呈现时间 vblank 为相位基准。
        """
        phase = vblank + 0.2 * period
        cycles = math.floor((last_wake - phase) / period + 0.5) + divisor
        return phase + cycles * period


class AnimationClock:
    """动画时间：按名义帧间隔匀速推进，缓慢跟踪真实时钟，滤掉唤醒抖动。"""

    def __init__(self, now: float) -> None:
        self._time = now

    def advance(self, now: float, step: float) -> float:
        predicted = self._time + step
        error = now - predicted
        if abs(error) > 4.0 * step:
            self._time = now
        else:
            self._time = predicted + error * 0.08
        return self._time
