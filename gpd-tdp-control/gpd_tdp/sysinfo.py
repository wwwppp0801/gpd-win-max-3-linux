"""Unprivileged readers for sysfs / state. All functions take an optional root for tests."""
import os

from . import config


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def find_hwmon(name, root=None):
    base = os.path.join(root or config.SYSFS_ROOT, "class", "hwmon")
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return None
    for entry in entries:
        path = os.path.join(base, entry)
        if _read(os.path.join(path, "name")) == name:
            return path
    return None


def read_tctl(root=None):
    """Tctl in °C (float) from k10temp temp1_input, or None."""
    hw = find_hwmon("k10temp", root)
    if not hw:
        return None
    raw = _read(os.path.join(hw, "temp1_input"))
    try:
        return int(raw) / 1000.0
    except (TypeError, ValueError):
        return None


def read_gpu_power(root=None):
    """amdgpu power1_average (falls back to power1_input) in W, or None."""
    hw = find_hwmon("amdgpu", root)
    if not hw:
        return None
    for fname in ("power1_average", "power1_input"):
        raw = _read(os.path.join(hw, fname))
        try:
            return int(raw) / 1_000_000.0
        except (TypeError, ValueError):
            continue
    return None


def read_ac_online(root=None):
    """True on AC, False on battery, None if unknown."""
    base = os.path.join(root or config.SYSFS_ROOT, "class", "power_supply")
    raw = _read(os.path.join(base, "ACAD", "online"))
    if raw is None:
        try:
            for entry in sorted(os.listdir(base)):
                if _read(os.path.join(base, entry, "type")) == "Mains":
                    raw = _read(os.path.join(base, entry, "online"))
                    break
        except OSError:
            pass
    if raw in ("0", "1"):
        return raw == "1"
    return None


def read_battery_percent(root=None):
    base = os.path.join(root or config.SYSFS_ROOT, "class", "power_supply")
    raw = _read(os.path.join(base, "BATT", "capacity"))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def read_platform_profile(root=None):
    return _read(os.path.join(root or config.SYSFS_ROOT, "firmware", "acpi", "platform_profile"))


def read_state(path=None):
    """Parse /var/lib/gpd-tdp/state (key=value). Returns {} if missing/invalid."""
    text = _read(path or config.STATE_FILE)
    if not text:
        return {}
    data = dict(line.partition("=")[::2] for line in text.splitlines() if "=" in line)
    try:
        watts = int(data.get("watts", ""))
    except ValueError:
        return {}
    if not config.MIN_W <= watts <= config.MAX_W:
        return {}
    return {"watts": watts, "profile": data.get("profile", "")}


def write_state(watts, profile="", path=None):
    path = path or config.STATE_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(f"watts={int(watts)}\nprofile={profile}\n")


def autostart_enabled(path=None):
    return os.path.exists(path or config.AUTOSTART_FLAG)


def find_ryzenadj():
    for p in config.RYZENADJ_CANDIDATES:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def find_pkexec():
    for p in config.PKEXEC_CANDIDATES:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def install_status():
    """Which privileged pieces are present. 'ok' means TDP writes are possible."""
    helper = os.path.isfile(config.HELPER_PATH) and os.access(config.HELPER_PATH, os.X_OK)
    polkit = os.path.isfile(config.POLKIT_ACTION_FILE)
    pkexec = find_pkexec()
    ryz = find_ryzenadj()
    return {
        "helper": helper,
        "polkit": polkit,
        "pkexec": bool(pkexec),
        "ryzenadj": bool(ryz),
        "ryzenadj_path": ryz or "",
        "ok": bool(helper and polkit and pkexec and ryz),
    }
