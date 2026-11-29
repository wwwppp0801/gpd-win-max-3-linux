import json
import os
import stat

import pytest


@pytest.mark.parametrize("w", ["15", "25", "45", "80", "110", "37"])
def test_apply_accepts_valid(helper, w):
    func, args = helper.dispatch(["apply", w])
    assert func is helper.cmd_apply
    assert args == (int(w), None)


@pytest.mark.parametrize("w", ["14", "111", "0", "-5", "45.5", "4e1", "045", " 45", "45 ", "", "abc",
                               "1000", "45;rm", "0x2d"])
def test_apply_rejects_invalid_watts(helper, w):
    assert helper.main(["apply", w]) == 2


@pytest.mark.parametrize("argv", [
    [], ["foo"], ["apply"], ["apply", "45", "turbo"], ["apply", "45", "auto", "x"],
    ["status", "x"], ["read", "--all"], ["autostart"], ["autostart", "yes"],
    ["autostart", "on", "off"], ["--help"], ["apply-from-state", "1"], ["APPLY", "45"],
])
def test_rejects_everything_else(helper, argv):
    assert helper.main(argv) == 2


@pytest.mark.parametrize("p", ["auto", "low-power", "balanced", "performance"])
def test_apply_with_profile(helper, p):
    _func, args = helper.dispatch(["apply", "60", p])
    assert args == (60, p)


def test_privileged_commands_need_root(helper, monkeypatch):
    monkeypatch.setattr(helper.os, "geteuid", lambda: 1000)
    assert helper.main(["apply", "45"]) == 1
    assert helper.main(["autostart", "on"]) == 1


def test_status_json_shape(helper, capsys):
    assert helper.main(["status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) >= {"version", "ryzenadj", "autostart", "state", "platform_profile"}
    assert data["ryzenadj"] is False
    assert data["autostart"] is False


def test_read_json_shape_without_ryzenadj(helper, capsys):
    helper.write_state(55, "auto")
    assert helper.main(["read"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) >= {"watts", "source", "info", "ryzenadj"}
    assert data == {**data, "watts": 55, "source": "state", "ryzenadj": False}
    assert "install.sh" in data["info"]


def test_read_without_state(helper, capsys):
    helper.main(["read"])
    data = json.loads(capsys.readouterr().out)
    assert data["watts"] is None and data["source"] == "none"


def test_watts_to_mw(helper):
    assert helper.watts_to_mw(25) == 25000
    assert helper.watts_to_mw(110) == 110000


def test_build_apply_cmd(helper):
    assert helper.build_apply_cmd("/x/ryzenadj", 45, False) == [
        "/x/ryzenadj", "--stapm-limit=45000", "--slow-limit=45000", "--fast-limit=45000"]
    assert helper.build_apply_cmd("/x/ryzenadj", 80, True)[-1] == "--apu-slow-limit=80000"


def test_state_round_trip(helper):
    assert helper.read_state() == {}
    helper.write_state(60, "performance")
    assert helper.read_state() == {"watts": 60, "profile": "performance"}
    helper.write_state(35, "")
    assert helper.read_state() == {"watts": 35, "profile": ""}


def test_state_rejects_garbage(helper):
    os.makedirs(helper.STATE_DIR)
    with open(helper.STATE_FILE, "w") as f:
        f.write("watts=999\n")
    assert helper.read_state() == {}


def test_parse_info_watts(helper):
    table = ("| STAPM LIMIT         |    71.000 | stapm-limit        |\n"
             "| PPT LIMIT SLOW      |    52.000 | slow-limit         |\n")
    assert helper.parse_info_watts(table) == 52
    assert helper.parse_info_watts("refresh_table failed") is None


def _fake_ryzenadj(tmp_path, body):
    path = tmp_path / "ryzenadj"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_apply_end_to_end_with_fake_binary(helper, tmp_path, monkeypatch, capsys):
    log = tmp_path / "calls"
    fake = _fake_ryzenadj(tmp_path, f'''
if [ "$1" = "-h" ]; then echo "  --apu-slow-limit=<u32>"; exit 0; fi
echo "$@" >> {log}
echo "Sucessfully set stapm_limit to 45000"
''')
    monkeypatch.setattr(helper, "RYZENADJ_CANDIDATES", (str(fake),))
    monkeypatch.setattr(helper.os, "geteuid", lambda: 0)
    monkeypatch.setattr(helper, "POWERPROFILESCTL", str(tmp_path / "none"))
    (tmp_path / "platform_profile_choices").write_text("low-power balanced performance\n")
    (tmp_path / "platform_profile").write_text("balanced\n")
    assert helper.main(["apply", "80", "auto"]) == 0
    assert log.read_text().split() == ["--stapm-limit=80000", "--slow-limit=80000",
                                       "--fast-limit=80000", "--apu-slow-limit=80000"]
    assert helper.read_state() == {"watts": 80, "profile": "auto"}
    assert (tmp_path / "platform_profile").read_text() == "performance"
    assert json.loads((tmp_path / "state" / "caps.json").read_text())["apu_slow_limit"] is True


def test_apply_reports_ryzenadj_failure(helper, tmp_path, monkeypatch, capsys):
    fake = _fake_ryzenadj(tmp_path, 'echo "Failed to set stapm_limit" >&2; exit 0\n')
    monkeypatch.setattr(helper, "RYZENADJ_CANDIDATES", (str(fake),))
    monkeypatch.setattr(helper.os, "geteuid", lambda: 0)
    assert helper.main(["apply", "45"]) == 1
    assert "Failed to set" in capsys.readouterr().err
    assert helper.read_state() == {}


def test_profile_for_watts_thresholds(helper):
    assert [helper.profile_for_watts(w) for w in (15, 35, 40, 55, 60, 110)] == [
        "low-power", "low-power", "balanced", "balanced", "performance", "performance"]
