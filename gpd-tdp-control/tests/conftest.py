import importlib.machinery
import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
HELPER_PATH = os.path.join(ROOT, "helper", "gpd-tdp-helper")


def load_helper():
    loader = importlib.machinery.SourceFileLoader("gpd_tdp_helper", HELPER_PATH)
    spec = importlib.util.spec_from_loader("gpd_tdp_helper", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def helper(tmp_path, monkeypatch):
    mod = load_helper()
    state_dir = tmp_path / "state"
    monkeypatch.setattr(mod, "STATE_DIR", str(state_dir))
    monkeypatch.setattr(mod, "STATE_FILE", str(state_dir / "state"))
    monkeypatch.setattr(mod, "AUTOSTART_FLAG", str(state_dir / "autostart"))
    monkeypatch.setattr(mod, "CAPS_FILE", str(state_dir / "caps.json"))
    monkeypatch.setattr(mod, "RYZENADJ_CANDIDATES", (str(tmp_path / "no-ryzenadj"),))
    monkeypatch.setattr(mod, "PLATFORM_PROFILE", str(tmp_path / "platform_profile"))
    monkeypatch.setattr(mod, "PLATFORM_PROFILE_CHOICES", str(tmp_path / "platform_profile_choices"))
    return mod
