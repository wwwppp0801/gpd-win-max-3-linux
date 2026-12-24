#!/usr/bin/env python3
"""屏保资源占用与内存泄漏基准（只依赖标准库 + 系统 GTK4）。

默认在独立 D-Bus、独立 XDG_RUNTIME_DIR 的 headless gnome-shell（2400x1504@165）里运行，
不影响当前桌面，也不会读写真实的 gsettings。--current-session 改为在当前桌面全屏显示。
GPU 数据取自 /proc/PID/fdinfo 的 drm-engine-*（按 drm-client-id 去重）。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

APP_DIR = Path(__file__).resolve().parents[1]
TICKS = os.sysconf("SC_CLK_TCK")


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICKS


def gpu_seconds(pid: int) -> dict[str, float]:
    clients: dict[tuple[str, str], int] = {}
    for info in Path(f"/proc/{pid}/fdinfo").iterdir():
        try:
            lines = info.read_text().splitlines()
        except OSError:
            continue
        values = dict(line.split(":", 1) for line in lines if line.startswith("drm-"))
        client = values.get("drm-client-id", "").strip()
        for key, value in values.items():
            if key.startswith("drm-engine-") and value.endswith(" ns"):
                slot = (client, key.removeprefix("drm-engine-"))
                clients[slot] = max(clients.get(slot, 0), int(value.split()[0]))
    totals: dict[str, float] = {}
    for (_client, engine), ns in clients.items():
        totals[engine] = totals.get(engine, 0.0) + ns / 1e9
    return totals


def memory_kib(pid: int) -> dict[str, int]:
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    wanted = {"VmRSS", "RssAnon", "VmSize"}
    result = {k: int(v.split()[0]) for k, v in (x.split(":", 1) for x in status) if k in wanted}
    gtt: dict[str, int] = {}
    for info in Path(f"/proc/{pid}/fdinfo").iterdir():
        try:
            lines = info.read_text().splitlines()
        except OSError:
            continue
        values = dict(line.split(":", 1) for line in lines if line.startswith("drm-"))
        if "drm-client-id" in values:
            gtt[values["drm-client-id"]] = sum(
                int(values.get(k, "0").split()[0]) for k in ("drm-memory-gtt", "drm-memory-vram")
            )
    result["GPU"] = sum(gtt.values())
    result["fd"] = len(os.listdir(f"/proc/{pid}/fd"))
    return result


def run_inner(args: argparse.Namespace) -> int:
    """被测进程：正常走 CLI 入口，只额外记录 frame clock 的出帧时刻。"""
    sys.path.insert(0, str(args.app_dir))
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    times: list[int] = []

    def attach() -> bool:
        windows = Gtk.Window.list_toplevels()
        clock = windows[0].get_frame_clock() if windows else None
        if clock is None:
            return True
        if hasattr(app, "SceneRenderer"):
            original = app.SceneRenderer.render

            def render(*render_args: object) -> None:
                times.append(clock.get_frame_time())
                original(*render_args)

            app.SceneRenderer.render = render
        else:  # 旧版 GSK 实现：每个 tick 都重绘
            clock.connect("after-paint", lambda c: times.append(c.get_frame_time()))
        return False

    def report() -> bool:
        gaps = sorted(b - a for a, b in zip(times, times[1:]))
        if gaps:
            stats = {
                "fps": round(1e6 * len(gaps) / sum(gaps), 1),
                "median_ms": round(gaps[len(gaps) // 2] / 1000, 2),
                "p99_ms": round(gaps[int(len(gaps) * 0.99)] / 1000, 2),
                "max_ms": round(gaps[-1] / 1000, 2),
            }
            Path(args.inner).write_text(json.dumps(stats))
        times.clear()
        return True

    from oled_saver import app

    GLib.timeout_add(100, attach)
    GLib.timeout_add_seconds(5, report)
    from oled_saver.cli import main

    return main(["--preview", "--seed", "42", *args.saver_args])


def measure(args: argparse.Namespace, shell_pid: int | None) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        stats = Path(tmp) / "frames.json"
        command = [
            sys.executable, "-B", __file__, "--inner", str(stats), "--app-dir", str(args.app_dir),
            "--", *args.saver_args,
        ]
        with subprocess.Popen(command, stderr=subprocess.DEVNULL) as app:
            pids = {"saver": app.pid} | ({"gnome-shell": shell_pid} if shell_pid else {})
            try:
                time.sleep(args.warmup)
                if app.poll() is not None:
                    print(f"被测进程提前退出，返回码 {app.returncode}", file=sys.stderr)
                    return 1
                begin = time.monotonic()
                before = {n: (cpu_seconds(p), gpu_seconds(p)) for n, p in pids.items()}
                first = memory_kib(app.pid)
                print("时间(s)  RSS(KiB)  匿名(KiB)  VmSize(KiB)  GPU内存(KiB)  fd", flush=True)
                while True:
                    elapsed = time.monotonic() - begin
                    last = memory_kib(app.pid)
                    print(
                        f"{elapsed:7.0f}  {last['VmRSS']:8d}  {last['RssAnon']:9d}"
                        f"  {last['VmSize']:11d}  {last['GPU']:12d}  {last['fd']:3d}",
                        flush=True,
                    )
                    if elapsed >= args.seconds:
                        break
                    time.sleep(min(args.interval, max(0.05, args.seconds - elapsed)))
                wall = time.monotonic() - begin
                for name, pid in pids.items():
                    cpu0, gpu0 = before[name]
                    gpu = "  ".join(
                        f"{k} {(v - gpu0.get(k, 0.0)) * 100 / wall:.2f}%"
                        for k, v in sorted(gpu_seconds(pid).items())
                        if v - gpu0.get(k, 0.0) > 0
                    )
                    print(f"{name:12s} CPU {(cpu_seconds(pid) - cpu0) * 100 / wall:.2f}%  {gpu}")
                growth = last["RssAnon"] - first["RssAnon"]
                print(f"匿名内存变化 {growth:+d} KiB / {wall:.0f}s")
                if stats.exists():
                    print(f"帧统计 {stats.read_text()}")
                return 0
            finally:
                if app.poll() is None:
                    app.send_signal(signal.SIGTERM)


def children(pid: int) -> list[int]:
    return [int(p) for p in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]


def wait_until(condition, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def cycle(args: argparse.Namespace) -> int:
    """端到端：守护进程空闲弹出 → 注入鼠标移动 → 淡出退出，反复多次并观察常驻内存。"""
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    name = "org.gnome.Mutter.RemoteDesktop"

    def call(path: str, interface: str, method: str, params: GLib.Variant | None = None) -> tuple:
        return bus.call_sync(
            name, path, interface, method, params, None, Gio.DBusCallFlags.NONE, 5000, None
        ).unpack()

    session = call("/org/gnome/Mutter/RemoteDesktop", name, "CreateSession")[0]
    call(session, f"{name}.Session", "Start")
    env = os.environ | {"PYTHONPATH": str(args.app_dir), "PYTHONDONTWRITEBYTECODE": "1"}
    with subprocess.Popen(
        [sys.executable, "-m", "oled_saver", "--idle", "1"], env=env, stderr=subprocess.DEVNULL
    ) as daemon:
        try:
            print("轮次  守护进程RSS(KiB)  匿名(KiB)  fd  退出耗时(s)", flush=True)
            for index in range(1, args.cycles + 1):
                if not wait_until(lambda: children(daemon.pid), 10):
                    print("展示进程没有弹出", file=sys.stderr)
                    return 1
                time.sleep(2.0)
                begin = time.monotonic()
                for _ in range(10):
                    call(
                        session, f"{name}.Session", "NotifyPointerMotionRelative",
                        GLib.Variant("(dd)", (6.0, 4.0)),
                    )
                    time.sleep(0.02)
                if not wait_until(lambda: not children(daemon.pid), 5):
                    print("鼠标输入后展示进程没有退出", file=sys.stderr)
                    return 1
                took = time.monotonic() - begin
                mem = memory_kib(daemon.pid)
                if index == 1 or index % 5 == 0:
                    print(
                        f"{index:4d}  {mem['VmRSS']:15d}  {mem['RssAnon']:9d}  {mem['fd']:2d}"
                        f"  {took:.2f}", flush=True,
                    )
            cpu, begin = cpu_seconds(daemon.pid), time.monotonic()
            wait_until(lambda: children(daemon.pid), 10)
            time.sleep(10)
            used = (cpu_seconds(daemon.pid) - cpu) * 100 / (time.monotonic() - begin)
            print(f"展示期间守护进程 CPU {used:.2f}%")
            return 0
        finally:
            daemon.send_signal(signal.SIGTERM)


def isolated(args: argparse.Namespace) -> int:
    runtime = tempfile.mkdtemp(prefix="oled-bench-")
    env = os.environ | {
        "XDG_RUNTIME_DIR": runtime,
        "XDG_CONFIG_HOME": f"{runtime}/config",
        "GSETTINGS_BACKEND": "keyfile",
        "GDK_BACKEND": "wayland",
        "WAYLAND_DISPLAY": "oled-bench",
        "OLED_BENCH_NESTED": "1",
    }
    env.pop("DISPLAY", None)
    # 全新配置下 GNOME 会弹欢迎对话框并截走全部输入
    keyfile = Path(runtime) / "config/glib-2.0/settings/keyfile"
    keyfile.parent.mkdir(parents=True)
    keyfile.write_text("[org/gnome/shell]\nwelcome-dialog-last-shown-version='999'\n")
    try:
        return subprocess.run(
            ["dbus-run-session", "--", sys.executable, "-B", *sys.argv], env=env,
            stderr=None if args.verbose else subprocess.DEVNULL,
        ).returncode
    finally:
        # gvfs / 文档门户可能在 runtime 目录里挂载了 FUSE，先卸载再删除
        for mount in ("gvfs", "doc"):
            subprocess.run(
                ["fusermount3", "-uz", f"{runtime}/{mount}"], stderr=subprocess.DEVNULL
            )
        shutil.rmtree(runtime, ignore_errors=True)


def leave_overview() -> None:
    """headless 会话启动后停在活动概览，窗口既拿不到输入也不是真正的全屏合成路径。"""
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    target = ("org.gnome.Shell", "/org/gnome/Shell", "org.freedesktop.DBus.Properties")

    def call(method: str, params: GLib.Variant) -> tuple | None:
        return bus.call_sync(
            *target, method, params, None, Gio.DBusCallFlags.NONE, 5000, None
        ).unpack()

    prop = ("org.gnome.Shell", "OverviewActive")
    call("Set", GLib.Variant("(ssv)", (*prop, GLib.Variant("b", False))))
    if not wait_until(lambda: not call("Get", GLib.Variant("(ss)", prop))[0], 5):
        raise RuntimeError("无法退出 GNOME 活动概览")
    time.sleep(1)


def nested(args: argparse.Namespace) -> int:
    shell_env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "GDK_BACKEND")}
    socket = Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]
    with subprocess.Popen(
        ["gnome-shell", "--headless", "--no-x11", "--wayland-display", socket.name,
         "--virtual-monitor", args.monitor],
        env=shell_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as shell:
        try:
            for _ in range(80):
                if socket.exists():
                    break
                time.sleep(0.25)
            time.sleep(4)
            leave_overview()
            return cycle(args) if args.cycles else measure(args, shell.pid)
        finally:
            shell.send_signal(signal.SIGTERM)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30.0, help="采样时长")
    parser.add_argument("--interval", type=float, default=5.0, help="内存采样间隔")
    parser.add_argument("--warmup", type=float, default=6.0, help="采样前等待")
    parser.add_argument("--monitor", default="2400x1504@165", help="虚拟显示器规格")
    parser.add_argument("--app-dir", type=Path, default=APP_DIR, help="被测 oled-saver 目录")
    parser.add_argument("--current-session", action="store_true", help="在当前桌面上测试")
    parser.add_argument("--cycles", type=int, default=0, help="改测 N 次弹出/退出循环")
    parser.add_argument("--verbose", action="store_true", help="显示隔离会话的 stderr")
    parser.add_argument("--inner", help=argparse.SUPPRESS)
    parser.add_argument("saver_args", nargs="*", help="-- 之后的参数传给 oled-saver")
    args = parser.parse_args()
    if args.inner:
        return run_inner(args)
    if args.current_session:
        found = subprocess.run(["pgrep", "-ox", "gnome-shell"], capture_output=True, text=True)
        return measure(args, int(found.stdout) if found.stdout else None)
    return nested(args) if os.environ.get("OLED_BENCH_NESTED") else isolated(args)


if __name__ == "__main__":
    sys.exit(main())
