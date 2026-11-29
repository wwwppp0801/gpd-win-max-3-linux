"""Static configuration. Edit PRESETS to change the preset buttons."""

VERSION = "1.0.0"
APP_ID = "org.gpd.TdpControl"
APP_NAME = "GPD 功耗控制"

MIN_W = 15
MAX_W = 110
STEP_W = 5
HIGH_W = 100
HOT_C = 95
DEBOUNCE_MS = 300
REFRESH_S = 2

# (watts, label, platform profile used in 自动 mode)
PRESETS = [
    (25, "省电", "low-power"),
    (35, "轻载", "low-power"),
    (45, "平衡", "balanced"),
    (60, "高性能", "performance"),
    (80, "狂暴", "performance"),
]

# (key, label) for the 系统配置 row; "auto" follows the TDP.
PROFILE_MODES = [
    ("auto", "自动（跟随功耗）"),
    ("low-power", "省电"),
    ("balanced", "平衡"),
    ("performance", "性能"),
]

HELPER_PATH = "/usr/local/libexec/gpd-tdp-helper"
POLKIT_ACTION_FILE = "/usr/share/polkit-1/actions/org.gpd.tdp.policy"
PKEXEC_CANDIDATES = ("/usr/bin/pkexec", "/bin/pkexec")
RYZENADJ_CANDIDATES = ("/usr/local/bin/ryzenadj", "/usr/bin/ryzenadj")
STATE_DIR = "/var/lib/gpd-tdp"
STATE_FILE = STATE_DIR + "/state"
AUTOSTART_FLAG = STATE_DIR + "/autostart"
SYSFS_ROOT = "/sys"


def watts_to_mw(watts):
    return int(watts) * 1000


def clamp_watts(watts):
    w = int(round(float(watts) / STEP_W) * STEP_W)
    return max(MIN_W, min(MAX_W, w))


def profile_for_watts(watts):
    """Platform profile for 自动 mode: exact preset mapping, else thresholds."""
    for w, _label, profile in PRESETS:
        if w == watts:
            return profile
    if watts <= 35:
        return "low-power"
    if watts <= 55:
        return "balanced"
    return "performance"


def resolve_profile(mode, watts):
    return profile_for_watts(watts) if mode == "auto" else mode


def preset_label(watts):
    for w, label, _profile in PRESETS:
        if w == watts:
            return label
    return None
