import pytest

from gpd_tdp import sysinfo


def _w(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


@pytest.fixture
def fake_sys(tmp_path):
    root = tmp_path / "sys"
    hw = root / "class" / "hwmon"
    _w(hw / "hwmon0" / "name", "ACAD")
    _w(hw / "hwmon3" / "name", "nvme")
    _w(hw / "hwmon3" / "temp1_input", "40000")
    _w(hw / "hwmon4" / "name", "k10temp")
    _w(hw / "hwmon4" / "temp1_input", "96125")
    _w(hw / "hwmon6" / "name", "amdgpu")
    _w(hw / "hwmon6" / "power1_average", "12975000")
    ps = root / "class" / "power_supply"
    _w(ps / "ACAD" / "online", "0")
    _w(ps / "ACAD" / "type", "Mains")
    _w(ps / "BATT" / "capacity", "77")
    _w(root / "firmware" / "acpi" / "platform_profile", "balanced")
    return str(root)


def test_hwmon_parsing(fake_sys):
    assert sysinfo.find_hwmon("k10temp", fake_sys).endswith("hwmon4")
    assert sysinfo.read_tctl(fake_sys) == pytest.approx(96.125)
    assert sysinfo.read_gpu_power(fake_sys) == pytest.approx(12.975)
    assert sysinfo.read_ac_online(fake_sys) is False
    assert sysinfo.read_battery_percent(fake_sys) == 77
    assert sysinfo.read_platform_profile(fake_sys) == "balanced"


def test_gpu_power_falls_back_to_input(fake_sys, tmp_path):
    hw = tmp_path / "sys" / "class" / "hwmon" / "hwmon6"
    (hw / "power1_average").unlink()
    _w(hw / "power1_input", "5000000")
    assert sysinfo.read_gpu_power(fake_sys) == pytest.approx(5.0)


def test_ac_falls_back_to_mains_type(tmp_path):
    root = tmp_path / "sys"
    _w(root / "class" / "power_supply" / "ADP1" / "type", "Mains")
    _w(root / "class" / "power_supply" / "ADP1" / "online", "1")
    assert sysinfo.read_ac_online(str(root)) is True


def test_missing_everything(tmp_path):
    root = str(tmp_path / "empty")
    assert sysinfo.read_tctl(root) is None
    assert sysinfo.read_gpu_power(root) is None
    assert sysinfo.read_ac_online(root) is None
    assert sysinfo.read_platform_profile(root) is None


def test_garbage_values(tmp_path):
    root = tmp_path / "sys"
    _w(root / "class" / "hwmon" / "hwmon0" / "name", "k10temp")
    _w(root / "class" / "hwmon" / "hwmon0" / "temp1_input", "n/a")
    assert sysinfo.read_tctl(str(root)) is None


def test_state_round_trip(tmp_path):
    path = str(tmp_path / "gpd-tdp" / "state")
    assert sysinfo.read_state(path) == {}
    sysinfo.write_state(80, "auto", path)
    assert sysinfo.read_state(path) == {"watts": 80, "profile": "auto"}
    sysinfo.write_state(5, "", path)
    assert sysinfo.read_state(path) == {}


def test_state_compatible_with_helper(helper, tmp_path):
    helper.write_state(45, "balanced")
    assert sysinfo.read_state(helper.STATE_FILE) == {"watts": 45, "profile": "balanced"}
