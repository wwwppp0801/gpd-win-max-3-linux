import configparser
from pathlib import Path

from gpd_tdp import config

ROOT = Path(__file__).resolve().parents[1]


def load_desktop():
    path = ROOT / "data" / f"{config.APP_ID}.desktop"
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(path, encoding="utf-8")
    return parser["Desktop Entry"]


def test_desktop_file_id_matches_application_id():
    # gnome-shell 按 Wayland app-id（= GApplication ID）匹配桌面文件，
    # 文件名不一致会导致 dock 图标和悬停标题都退回默认值。
    assert (ROOT / "data" / f"{config.APP_ID}.desktop").is_file()


def test_desktop_name_and_icon():
    entry = load_desktop()
    assert entry["Name"] == config.APP_NAME
    assert entry["Icon"] in ("gpd-tdp-control", config.APP_ID)
    assert (ROOT / "data" / f"{entry['Icon']}.svg").is_file()
