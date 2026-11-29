import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import backend, config, sysinfo  # noqa: E402

CSS = b"""
.tdp-value { font-size: 56px; font-weight: 800; font-feature-settings: "tnum"; }
.tdp-unit { font-size: 22px; font-weight: 600; opacity: 0.7; }
.preset-btn { padding: 6px 2px; }
.preset-btn label { font-size: 12px; }
.mono { font-family: monospace; font-size: 10px; }
"""

PMTABLE_EXPLAIN = (
    "Strix Halo（SMU BIOS 接口 v25）上，上游 RyzenAdj 读取 PM 表时会报 "
    "\"PM table size mismatch\"，因此 ryzenadj -i 无法显示实时限值。"
    "这只影响监控：写入功耗限制（--stapm/slow/fast-limit）仍然可靠。"
    "如需 -i，可用 sudo ./install.sh --patch-pmtable 重新编译（参见 RyzenAdj issue #363）。"
)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=config.APP_NAME)
        self.set_default_size(420, 620)
        self.set_size_request(360, 400)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.status = sysinfo.install_status()
        state = sysinfo.read_state()
        self._suppress = True
        self._debounce_id = 0
        self._applied_watts = state.get("watts")
        self._mode = state.get("profile") or "auto"
        if self._mode not in [k for k, _ in config.PROFILE_MODES]:
            self._mode = "auto"

        self.toasts = Adw.ToastOverlay()
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="刷新状态")
        refresh.connect("clicked", lambda *_: self.refresh_all())
        header.pack_end(refresh)
        toolbar.add_top_bar(header)

        self.install_banner = Adw.Banner(title="未安装，请先运行 install.sh（目前只能调整系统配置）")
        self.warn_banner = Adw.Banner()
        toolbar.add_top_bar(self.install_banner)
        toolbar.add_top_bar(self.warn_banner)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                       margin_top=12, margin_bottom=18, margin_start=12, margin_end=12)
        clamp = Adw.Clamp(maximum_size=560, child=page)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp,
                                      vexpand=True)
        toolbar.set_content(scroller)
        self.toasts.set_child(toolbar)
        self.set_content(self.toasts)

        page.append(self._build_hero())
        page.append(self._build_presets())
        page.append(self._build_tdp_group())
        page.append(self._build_readings_group())
        page.append(self._build_system_group())
        page.append(self._build_footer_group())

        initial = state.get("watts") or 45
        self.adjustment.set_value(initial)
        self._update_target_ui(initial)
        self._suppress = False

        self.refresh_all()
        self._timer = GLib.timeout_add_seconds(config.REFRESH_S, self._tick)
        self.connect("close-request", self._on_close)

    # ---------- UI construction ----------
    def _build_hero(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.CENTER)
        row = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self.value_label = Gtk.Label(label="--", css_classes=["tdp-value"])
        unit = Gtk.Label(label="W", css_classes=["tdp-unit"], valign=Gtk.Align.END, margin_bottom=12)
        row.append(self.value_label)
        row.append(unit)
        self.value_caption = Gtk.Label(css_classes=["dim-label"])
        box.append(row)
        box.append(self.value_caption)
        return box

    def _build_presets(self):
        box = Gtk.Box(spacing=6, homogeneous=True)
        self.preset_buttons = {}
        for watts, label, _profile in config.PRESETS:
            btn = Gtk.ToggleButton(css_classes=["preset-btn"], tooltip_text=f"{watts} W {label}")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            inner.append(Gtk.Label(label=f"{watts}W", css_classes=["heading"]))
            inner.append(Gtk.Label(label=label))
            btn.set_child(inner)
            btn.connect("clicked", self._on_preset, watts)
            box.append(btn)
            self.preset_buttons[watts] = btn
        return box

    def _build_tdp_group(self):
        group = Adw.PreferencesGroup(title="功耗上限",
                                     description=f"{config.MIN_W}–{config.MAX_W} W，步进 {config.STEP_W} W，松手约 0.3 秒后生效")
        self.adjustment = Gtk.Adjustment(lower=config.MIN_W, upper=config.MAX_W,
                                         step_increment=config.STEP_W, page_increment=10)
        self.adjustment.connect("value-changed", self._on_value_changed)
        scale = Gtk.Scale(adjustment=self.adjustment, draw_value=False, hexpand=True,
                          margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        scale.set_round_digits(0)
        for watts, _label, _p in config.PRESETS:
            scale.add_mark(watts, Gtk.PositionType.BOTTOM, None)
        scale_row = Adw.PreferencesRow(activatable=False, child=scale)
        self.spin_row = Adw.SpinRow(title="目标功耗 (W)", adjustment=self.adjustment, digits=0,
                                    snap_to_ticks=True, numeric=True)
        group.add(scale_row)
        group.add(self.spin_row)
        return group

    def _build_readings_group(self):
        group = Adw.PreferencesGroup(title="实时读数", description=f"每 {config.REFRESH_S} 秒刷新")
        self.tctl_row = Adw.ActionRow(title="CPU 温度 (Tctl)")
        self.tctl_label = Gtk.Label()
        self.tctl_row.add_suffix(self.tctl_label)
        self.gpu_row = Adw.ActionRow(title="核显功耗 (PPT)")
        self.gpu_label = Gtk.Label()
        self.gpu_row.add_suffix(self.gpu_label)
        self.ac_row = Adw.ActionRow(title="供电")
        self.ac_label = Gtk.Label()
        self.ac_row.add_suffix(self.ac_label)
        for r in (self.tctl_row, self.gpu_row, self.ac_row):
            group.add(r)
        return group

    def _build_system_group(self):
        group = Adw.PreferencesGroup(title="系统")
        self.profile_row = Adw.ComboRow(title="系统配置",
                                        model=Gtk.StringList.new([l for _, l in config.PROFILE_MODES]))
        keys = [k for k, _ in config.PROFILE_MODES]
        self.profile_row.set_selected(keys.index(self._mode))
        self.profile_row.connect("notify::selected", self._on_profile_mode)
        self.autostart_row = Adw.SwitchRow(title="开机自动应用当前设置")
        self.autostart_row.connect("notify::active", self._on_autostart)
        group.add(self.profile_row)
        group.add(self.autostart_row)
        return group

    def _build_footer_group(self):
        group = Adw.PreferencesGroup(title="关于")
        self.version_row = Adw.ActionRow(title="版本", subtitle=f"{config.APP_NAME} {config.VERSION}")
        self.ryz_row = Adw.ActionRow(title="ryzenadj 状态")
        self.diag_row = Adw.ExpanderRow(title="诊断", subtitle="ryzenadj -i 信息表")
        self.diag_label = Gtk.Label(label=PMTABLE_EXPLAIN, wrap=True, xalign=0, selectable=True,
                                    margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        self.diag_button = Gtk.Button(label="读取 PM 表（需要授权）", halign=Gtk.Align.START,
                                      margin_start=12, margin_bottom=8)
        self.diag_button.connect("clicked", self._on_diag)
        diag_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        diag_box.append(self.diag_label)
        diag_box.append(self.diag_button)
        self.diag_row.add_row(Adw.PreferencesRow(activatable=False, child=diag_box))
        group.add(self.version_row)
        group.add(self.ryz_row)
        group.add(self.diag_row)
        return group

    # ---------- state refresh ----------
    def refresh_all(self):
        self.status = sysinfo.install_status()
        st = self.status
        self.install_banner.set_revealed(not st["ok"])
        if not st["helper"] or not st["polkit"]:
            self.install_banner.set_title("未安装，请先运行 install.sh（目前只能调整系统配置）")
        elif not st["ryzenadj"]:
            self.install_banner.set_title("未找到 ryzenadj，请重新运行 install.sh（目前只能调整系统配置）")
        elif not st["pkexec"]:
            self.install_banner.set_title("未找到 pkexec（polkit），无法提权调整功耗")

        if st["ryzenadj"]:
            self.ryz_row.set_subtitle(f"已安装：{st['ryzenadj_path']}；PM 表读取见“诊断”")
        else:
            self.ryz_row.set_subtitle("未安装，请先运行 install.sh")
        self.diag_button.set_sensitive(st["helper"] and st["pkexec"] and st["ryzenadj"])

        can_autostart = st["helper"] and st["pkexec"]
        self._suppress = True
        self.autostart_row.set_active(sysinfo.autostart_enabled())
        self._suppress = False
        self.autostart_row.set_sensitive(can_autostart)
        saved = sysinfo.read_state()
        if saved:
            self.autostart_row.set_subtitle(f"已保存：{saved['watts']} W，配置 {saved.get('profile') or '不变'}")
        else:
            self.autostart_row.set_subtitle("尚无已保存的设置" if can_autostart else "未安装，请先运行 install.sh")
        self._tick()
        self._update_target_ui(int(self.adjustment.get_value()))

    def _tick(self):
        t = sysinfo.read_tctl()
        if t is None:
            self.tctl_label.set_label("不可用")
            self.tctl_label.set_css_classes(["dim-label"])
        elif t >= config.HOT_C:
            self.tctl_label.set_label(f"{t:.0f} °C  HOT")
            self.tctl_label.set_css_classes(["error", "heading"])
        else:
            self.tctl_label.set_label(f"{t:.0f} °C")
            self.tctl_label.set_css_classes(["warning"] if t >= 85 else [])
        p = sysinfo.read_gpu_power()
        self.gpu_label.set_label("不可用" if p is None else f"{p:.1f} W")
        self.ac_online = sysinfo.read_ac_online()
        bat = sysinfo.read_battery_percent()
        bat_txt = f"（电量 {bat}%）" if bat is not None else ""
        self.ac_label.set_label({True: "交流电源", False: "电池", None: "未知"}[self.ac_online] + bat_txt)
        self.ac_label.set_css_classes(["warning"] if self.ac_online is False else [])
        self._update_warnings(int(self.adjustment.get_value()))
        return GLib.SOURCE_CONTINUE

    def _update_warnings(self, watts):
        msgs = []
        if getattr(self, "ac_online", None) is False:
            msgs.append("正在使用电池供电，实际功耗会被 EC 限制")
        if watts > config.HIGH_W:
            msgs.append("需要 180W 电源，电池/USB-C 供电会被 EC 限制")
        self.warn_banner.set_title("；".join(msgs))
        self.warn_banner.set_revealed(bool(msgs))

    def _update_target_ui(self, watts):
        self.value_label.set_label(str(watts))
        label = config.preset_label(watts)
        profile = config.resolve_profile(self._mode, watts)
        prof_txt = dict(config.PROFILE_MODES).get(profile, profile)
        parts = [f"目标功耗{' · ' + label if label else ''}"]
        if self._applied_watts == watts:
            parts.append("已应用")
        elif self._applied_watts is None:
            parts.append("尚未应用")
        else:
            parts.append(f"当前 {self._applied_watts} W")
        parts.append(f"系统配置：{prof_txt}")
        self.value_caption.set_label(" · ".join(parts))
        for w, btn in self.preset_buttons.items():
            btn.handler_block_by_func(self._on_preset)
            btn.set_active(w == watts)
            btn.handler_unblock_by_func(self._on_preset)
        self._update_warnings(watts)

    # ---------- handlers ----------
    def _on_preset(self, _btn, watts):
        self.adjustment.set_value(watts)
        self._update_target_ui(watts)

    def _on_value_changed(self, adj):
        watts = config.clamp_watts(adj.get_value())
        if watts != adj.get_value():
            adj.set_value(watts)
            return
        self._update_target_ui(watts)
        if self._suppress:
            return
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(config.DEBOUNCE_MS, self._apply_now)

    def _apply_now(self):
        self._debounce_id = 0
        self.apply(int(self.adjustment.get_value()))
        return GLib.SOURCE_REMOVE

    def apply(self, watts):
        mode = self._mode
        if not self.status["ok"]:
            self.toast("功耗未改变：未安装，请先运行 install.sh")
            if mode == "auto":
                self._set_profile_dbus(config.profile_for_watts(watts), quiet=True)
            return

        def done(ok, _out, msg):
            if ok:
                self._applied_watts = watts
                self.toast(f"已应用 {watts} W")
            else:
                self.toast(f"应用失败：{msg}")
            self.refresh_all()

        backend.call_helper(done, "apply", watts, mode)

    def _set_profile_dbus(self, profile, quiet=False):
        def done(ok, _out, msg):
            if not ok:
                self.toast(f"系统配置设置失败：{msg}")
            elif not quiet:
                self.toast(f"系统配置：{dict(config.PROFILE_MODES).get(profile, profile)}")
        backend.set_power_profile(profile, done)

    def _on_profile_mode(self, row, _pspec):
        self._mode = config.PROFILE_MODES[row.get_selected()][0]
        watts = int(self.adjustment.get_value())
        self._update_target_ui(watts)
        if self.status["ok"]:
            # helper sets the profile first, then re-applies the TDP limits and saves both
            self.apply(watts)
        else:
            self._set_profile_dbus(config.resolve_profile(self._mode, watts))

    def _on_autostart(self, row, _pspec):
        if self._suppress:
            return
        want = row.get_active()

        def done(ok, _out, msg):
            self.toast(msg if ok else f"设置失败：{msg}")
            self.refresh_all()

        backend.call_helper(done, "autostart", "on" if want else "off")

    def _on_diag(self, _btn):
        self.diag_button.set_sensitive(False)

        def done(ok, out, msg):
            self.diag_button.set_sensitive(True)
            if not ok:
                self.diag_label.set_label(f"读取失败：{msg}\n\n{PMTABLE_EXPLAIN}")
                return
            try:
                data = json.loads(out)
            except ValueError:
                self.diag_label.set_label(out)
                return
            if data.get("pmtable"):
                self.diag_label.set_css_classes(["mono"])
                self.diag_label.set_label(data.get("info", ""))
                if data.get("watts"):
                    self._applied_watts = data["watts"]
                    self._update_target_ui(int(self.adjustment.get_value()))
            else:
                self.diag_label.set_css_classes([])
                self.diag_label.set_label(f"{data.get('info', '')}\n\n{PMTABLE_EXPLAIN}".strip())

        backend.call_helper(done, "read")

    def toast(self, text):
        t = Adw.Toast(title=GLib.markup_escape_text(text[:300]), timeout=3)
        self.toasts.add_toast(t)

    def _on_close(self, *_):
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = 0
            self._apply_now()
        GLib.source_remove(self._timer)
        return False
