"""Async calls to the privileged helper (via pkexec) and to power-profiles-daemon."""
import shutil

from gi.repository import Gio, GLib

from . import config, sysinfo

PPD_NAME = "org.freedesktop.UPower.PowerProfiles"
PPD_PATH = "/org/freedesktop/UPower/PowerProfiles"


def helper_argv(*args):
    pkexec = sysinfo.find_pkexec() or "pkexec"
    return [pkexec, config.HELPER_PATH, *[str(a) for a in args]]


def _explain_pkexec(code, stderr):
    if code == 126:
        return "授权已取消"
    if code == 127:
        return "polkit 未授权（检查 polkit 规则是否安装）" + (f"：{stderr}" if stderr else "")
    return stderr or f"helper 退出码 {code}"


def run_async(argv, callback):
    """Run argv without blocking the UI; callback(ok, stdout, message)."""
    try:
        proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
    except GLib.Error as e:
        GLib.idle_add(lambda: callback(False, "", e.message) and False)
        return

    def done(p, res):
        try:
            _ok, out, errtxt = p.communicate_utf8_finish(res)
        except GLib.Error as e:
            callback(False, "", e.message)
            return
        code = p.get_exit_status() if p.get_if_exited() else -1
        out, errtxt = (out or "").strip(), (errtxt or "").strip()
        if code == 0:
            callback(True, out, errtxt or out)
        else:
            callback(False, out, _explain_pkexec(code, errtxt))

    proc.communicate_utf8_async(None, None, done)


def call_helper(callback, *args):
    run_async(helper_argv(*args), callback)


def set_power_profile(profile, callback):
    """Set ActiveProfile over D-Bus; fall back to `powerprofilesctl set`."""

    def fallback(reason):
        ctl = shutil.which("powerprofilesctl")
        if not ctl:
            callback(False, "", f"无法设置系统配置：{reason}")
            return
        run_async([ctl, "set", profile], callback)

    def on_bus(_src, res):
        try:
            bus = Gio.bus_get_finish(res)
        except GLib.Error as e:
            fallback(e.message)
            return

        def on_set(conn, r):
            try:
                conn.call_finish(r)
                callback(True, "", "")
            except GLib.Error as e:
                fallback(e.message)

        bus.call(PPD_NAME, PPD_PATH, "org.freedesktop.DBus.Properties", "Set",
                 GLib.Variant("(ssv)", (PPD_NAME, "ActiveProfile", GLib.Variant("s", profile))),
                 None, Gio.DBusCallFlags.NONE, 5000, None, on_set)

    Gio.bus_get(Gio.BusType.SYSTEM, None, on_bus)
