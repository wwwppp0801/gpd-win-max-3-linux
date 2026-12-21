"""命令行入口解析。"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import random
import sys
from typing import Sequence

from . import __version__
from .anim import render_frame_png
from .config import Config, load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oled-saver",
        description="面向 OLED 屏幕的纯黑低占比彩条屏保（GNOME Wayland）",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="指定配置文件路径（默认 ~/.config/oled-saver/config.json）",
    )
    parser.add_argument(
        "--idle",
        type=float,
        default=None,
        metavar="SECONDS",
        help="覆盖空闲触发阈值（秒）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        metavar="N",
        help="固定随机种子（默认每次启动随机生成曲线形态）",
    )

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--preview",
        action="store_true",
        help="立即全屏预览动画，任意输入退出",
    )
    mode_group.add_argument(
        "--smoke",
        action="store_true",
        help="冒烟模式：展示约 1.5 秒后自动淡出退出（适合 broadway 测试）",
    )
    mode_group.add_argument(
        "--dump-frame",
        type=Path,
        default=None,
        metavar="PATH",
        help="离屏渲染单帧 PNG（不依赖显示器）",
    )

    parser.add_argument(
        "--time",
        type=float,
        default=8.0,
        metavar="T",
        help="配合 --dump-frame 使用：渲染时间点（秒，默认 8.0）",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=1920,
        help="配合 --dump-frame 使用：输出宽度（默认 1920）",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=1200,
        help="配合 --dump-frame 使用：输出高度（默认 1200）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg: Config = load_config(args.config)
    if args.idle is not None:
        cfg = replace(cfg, idle_seconds=max(1.0, float(args.idle)))
    if args.seed is not None:
        cfg = replace(cfg, seed=max(0, int(args.seed)))
    elif args.dump_frame is None and cfg.seed == 0:
        # 每次启动随机生成一组曲线形态；--dump-frame 保持可复现
        cfg = replace(cfg, seed=random.randrange(1, 2**31))

    if args.dump_frame is not None:
        out = render_frame_png(
            args.dump_frame,
            width=max(64, args.width),
            height=max(64, args.height),
            t=args.time,
            cfg=cfg,
            opacity=1.0,
        )
        print(out)
        return 0

    mode = "daemon"
    if args.preview:
        mode = "preview"
    elif args.smoke:
        mode = "smoke"

    from .app import run_gui

    return run_gui(cfg, mode=mode)


if __name__ == "__main__":
    sys.exit(main())
