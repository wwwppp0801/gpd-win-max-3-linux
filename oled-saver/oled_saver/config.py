"""配置加载与校验。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from typing import Any


DEFAULT_CONFIG_PATH = Path(
    os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
) / "oled-saver" / "config.json"


@dataclass(frozen=True)
class Config:
    idle_seconds: float = 120.0
    style: str = "bezier"
    curves: int = 7
    bars: int = 7
    fps: int = 0
    idle_fps: int = 0
    dim_after_seconds: float = 90.0
    dim_brightness: float = 0.40
    brightness: float = 0.85
    speed: float = 2.2
    fade_in_seconds: float = 1.2
    fade_out_seconds: float = 0.35
    motion_threshold: float = 12.0
    text: str = "GENSPARK"
    text_size: float = 0.080
    text_alpha: float = 0.70
    suppress_notifications: bool = True
    seed: int = 0


def _clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN
        return default
    return max(lo, min(hi, num))


def _clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def config_from_dict(data: dict[str, Any] | None) -> Config:
    if not isinstance(data, dict):
        return Config()
    base = Config()
    style = data.get("style")
    if style not in ("bezier", "bars"):
        style = base.style
    text = data.get("text")
    if not isinstance(text, str):
        text = base.text
    else:
        text = text.strip()[:40]
    suppress = data.get("suppress_notifications")
    if not isinstance(suppress, bool):
        suppress = base.suppress_notifications
    fps = _clamp_int(data.get("fps"), base.fps, 0, 240)
    idle_upper = fps if fps > 0 else 240
    idle_fps = _clamp_int(data.get("idle_fps"), base.idle_fps, 0, idle_upper)
    if 0 < idle_fps < 5:
        idle_fps = min(5, idle_upper)
    return Config(
        idle_seconds=_clamp_float(data.get("idle_seconds"), base.idle_seconds, 1.0, 86400.0),
        style=style,
        curves=_clamp_int(data.get("curves"), base.curves, 2, 12),
        bars=_clamp_int(data.get("bars"), base.bars, 3, 12),
        fps=fps,
        idle_fps=idle_fps,
        dim_after_seconds=_clamp_float(
            data.get("dim_after_seconds"), base.dim_after_seconds, 0.0, 86400.0
        ),
        dim_brightness=_clamp_float(
            data.get("dim_brightness"), base.dim_brightness, 0.05, 1.0
        ),
        brightness=_clamp_float(data.get("brightness"), base.brightness, 0.15, 1.0),
        speed=_clamp_float(data.get("speed"), base.speed, 0.1, 4.0),
        fade_in_seconds=_clamp_float(data.get("fade_in_seconds"), base.fade_in_seconds, 0.1, 5.0),
        fade_out_seconds=_clamp_float(data.get("fade_out_seconds"), base.fade_out_seconds, 0.05, 2.0),
        motion_threshold=_clamp_float(data.get("motion_threshold"), base.motion_threshold, 1.0, 200.0),
        text=text,
        text_size=_clamp_float(data.get("text_size"), base.text_size, 0.02, 0.20),
        text_alpha=_clamp_float(data.get("text_alpha"), base.text_alpha, 0.0, 1.0),
        suppress_notifications=suppress,
        seed=_clamp_int(data.get("seed"), base.seed, 0, 2**31 - 1),
    )


def load_config(path: Path | None = None) -> Config:
    cfg_path = path or DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        return Config()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"oled-saver: 读取配置 {cfg_path} 失败，使用默认配置: {exc}", file=sys.stderr)
        return Config()
    return config_from_dict(raw)
