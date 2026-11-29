import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISPLAY_NUM = ":9"


def _broadwayd():
    return shutil.which("gtk4-broadwayd") or shutil.which("broadwayd")


@pytest.fixture
def broadway(tmp_path):
    binary = _broadwayd()
    if not binary:
        pytest.skip("broadwayd 不可用")
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
    except (ImportError, ValueError) as e:
        pytest.skip(f"GTK4/libadwaita 不可用：{e}")
    runtime = tmp_path / "xdg"
    runtime.mkdir(mode=0o700)
    env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime)}
    proc = subprocess.Popen([binary, DISPLAY_NUM], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    if proc.poll() is not None:
        pytest.skip("broadwayd 启动失败（端口被占用？）")
    yield env
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_gui_smoke(broadway):
    env = {**broadway, "GDK_BACKEND": "broadway", "BROADWAY_DISPLAY": DISPLAY_NUM,
           "PYTHONPATH": ROOT, "GSETTINGS_BACKEND": "memory"}
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    r = subprocess.run([sys.executable, "-m", "gpd_tdp", "--smoke"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "smoke-ok" in r.stdout
    assert "Traceback" not in r.stderr, r.stderr
