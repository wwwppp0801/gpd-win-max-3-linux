# GPD 功耗控制（gpd-tdp-control）

GPD Win Max 3（G1638-01，Ryzen AI MAX+ 395 "Strix Halo"）上的小型 GTK4/libadwaita 功耗上限调节工具。
通过 [RyzenAdj](https://github.com/FlyGoat/RyzenAdj) 把 STAPM / slow / fast（以及 apu-slow，若支持）限值统一设为同一个瓦数，并可同时切换系统电源配置（power-profiles-daemon / amd_pmf `platform_profile`）。

## 安装

```bash
cd ~/Projects/gpd-tdp-gui
sudo ./install.sh --dry-run      # 先预演，只打印动作
sudo ./install.sh                # 正式安装（幂等，可重复执行）
```

可选参数：

| 参数 | 作用 |
|---|---|
| `--no-ryzenadj` | 不编译 RyzenAdj，只装 GUI / helper / polkit / systemd |
| `--patch-pmtable` | 编译时放宽 PM 表长度检查，让 `ryzenadj -i` 在 Strix Halo 上可用（见下文） |
| `--rebuild` | 已装同版本也强制重新编译 |
| `--uninstall` | 卸载 |

安装内容：apt 依赖（cmake、build-essential、libpci-dev、libpciaccess-dev、git，缺什么装什么）→ 在 `/tmp` 编译 RyzenAdj v0.17.0 到 `/usr/local/bin/ryzenadj` → helper `/usr/local/libexec/gpd-tdp-helper` → polkit 策略/规则 → systemd 单元 → 程序 `/usr/local/lib/gpd-tdp/` + 启动器 `/usr/local/bin/gpd-tdp-control` → 应用菜单入口、图标、`~/桌面/GPD功耗控制.desktop`。

桌面入口的文件名必须等于 GApplication ID：`org.gpd.TdpControl.desktop`。GNOME（Wayland）按窗口的 app-id 匹配桌面文件，文件名不一致时 dock 会显示默认图标、悬停标题变成 `gpd-tdp-control` 之类的进程名。旧版 `gpd-tdp-control.desktop` 会在安装时自动删除（`tests/test_desktop.py` 守着这条约束）。
RyzenAdj 编译失败时其余部分照常安装，界面里仍可切换系统配置、查看状态。

不安装也能试用：`./run.sh`（“未安装”模式，只能切系统配置）。

## 使用

- 预设：**25W 省电 / 35W 轻载 / 45W 平衡 / 60W 高性能 / 80W 狂暴**。修改预设只需编辑 `gpd_tdp/config.py` 里的 `PRESETS` 列表。
- 滑块 / 数值框：15–110 W，步进 5 W，停止拖动约 0.3 秒后生效。
- 系统配置：`自动` 按功耗选择 —— 预设 25/35→省电，45→平衡，60/80→性能；自定义值 ≤35 W 省电、≤55 W 平衡、其余性能。也可固定为省电/平衡/性能。
  设置时先切系统配置，再写入 RyzenAdj 限值，因为 amd_pmf 切换配置时会重写自己的 SPL/PPT 表。
- “开机自动应用当前设置”：开启后开机和唤醒时会重新应用 `/var/lib/gpd-tdp/state` 里保存的值。
- 实时读数每 2 秒刷新：Tctl（k10temp）、核显 PPT（amdgpu `power1_average`）、交流/电池。Tctl ≥95 °C 时标红显示 HOT。

## 安全须知

- **超过 100 W 必须插 180 W 圆口电源。** 用电池或 USB-C 供电时 EC 会自行限功耗，设得再高也不会生效。
- 温控降频不会损坏硬件：SoC 到 Tjmax（约 100 °C）就会自动降频。持续高温只会让风扇更吵、性能变低。
- 设置在重启后失效（除非开启开机自动应用）；amd_pmf 或 BIOS 在插拔电源、切换配置时也可能覆盖这些限值，重新点一次即可。

## 权限模型

- GUI 以普通用户运行，只通过 `pkexec /usr/local/libexec/gpd-tdp-helper …` 提权。
- helper 只接受固定参数：`apply <15..110> [low-power|balanced|performance|auto]`、`apply-from-state`、`status`、`read`、`autostart on|off`。其他参数一律以退出码 2 拒绝。
- polkit 动作 `org.gpd.tdp.apply`：本地活动会话中的用户免口令（`allow_active=yes` + `50-gpd-tdp.rules`）。

**加固**：如果希望每次（有缓存）都要输入管理员口令，把 `/usr/share/polkit-1/rules.d/50-gpd-tdp.rules` 中的
`polkit.Result.YES` 改为 `polkit.Result.AUTH_ADMIN_KEEP`，并把 `/usr/share/polkit-1/actions/org.gpd.tdp.policy`
中的 `<allow_active>yes</allow_active>` 改为 `auth_admin_keep`（或者直接删掉 rules 文件）。改完立即生效。注意：重新运行 install.sh 会覆盖这些修改。

## 故障排查

- **“诊断”里提示 PM table size mismatch / refresh_table failed**：Strix Halo 的 SMU BIOS 接口 v25 中，ryzen_smu 报告的 PM 表（4136 B）比 RyzenAdj 预期的（3664 B）大，上游会拒绝读取（[RyzenAdj #363](https://github.com/FlyGoat/RyzenAdj/issues/363)）。这**只影响监控**，写入限值不受影响。用 `sudo ./install.sh --patch-pmtable` 重新编译，可把检查放宽为“表不小于预期即可”，只读取前 3664 字节。该问题只出现在加载了 ryzen_smu 模块的情况下；未加载时 RyzenAdj 走 `/dev/mem`，读取结果取决于内核 lockdown 状态。
- **点“应用”后提示“授权已取消”/“polkit 未授权”**：确认 `/usr/share/polkit-1/actions/org.gpd.tdp.policy` 存在、`pkexec` 可用，并且是在本地图形会话中运行（SSH 会话不是 active local）。
- **开机没有自动应用**：执行 `systemctl status gpd-tdp-boot.service`，检查 `/var/lib/gpd-tdp/autostart` 与 `/var/lib/gpd-tdp/state` 是否存在（单元带 `ConditionPathExists`，两个文件都存在才会运行）。唤醒后对应 `gpd-tdp-resume.service`。
- **设置后很快又变回去**：power-profiles-daemon / amd_pmf 可能重新写了限值。把系统配置固定到想要的档位后，再应用一次功耗。
- **ryzenadj 编译失败**：查看 install.sh 的输出，修复（通常是网络或 apt 问题）后重新运行即可，脚本是幂等的。

## 卸载

```bash
sudo ./install.sh --uninstall
```

会删除上面列出的所有文件、systemd 单元、`/var/lib/gpd-tdp` 和桌面快捷方式。`/usr/local/bin/ryzenadj` 只有在由本脚本安装时才会删除；apt 安装的编译依赖保留。

## 开发

```bash
./run.sh                          # 开发模式运行
python3 -m pytest tests/ -q       # 测试（GUI 冒烟需 broadwayd，缺失时自动跳过）
bash -n install.sh
```

本机没有系统级 pytest 时：`uv venv --system-site-packages .venv && uv pip install --python .venv/bin/python pytest`，然后用 `.venv/bin/python -m pytest tests/ -q`。

## 本机验证（2026-11-28）

在 GPD Win Max 3（G1638-01，Ryzen AI MAX+ 395）上实测：

- `ryzenadj -i` 可读 PM 表（用 `--patch-pmtable` 编译）。出厂 SMU 限值：STAPM 55 W / fast 80 W / slow 80 W / APU 80 W。
- `pkexec /usr/local/libexec/gpd-tdp-helper apply 45 auto` 免密码返回 0；回读 STAPM/fast/slow/APU 全部变为 45 W，`/var/lib/gpd-tdp/state` 写入 `watts=45`，系统档位保持 `balanced`（auto 映射正确）。
- `autostart on` 后 `gpd-tdp-boot.service` / `gpd-tdp-resume.service` 均变为 `enabled`；`autostart off` 恢复 `disabled`。
- 桌面图标 `~/桌面/GPD功耗控制.desktop` 可执行且 `metadata::trusted=true`，双击可直接启动。
- 75 个测试通过；`gpd-tdp-control --smoke` 在 Wayland 会话下正常退出。

安装坑：走代理时 `git clone` GitHub 会被 GnuTLS 重置（`error -110`）。`install.sh` 现在会自动退回 `codeload.github.com` 源码包下载（curl 稳定），无需手工处理。
