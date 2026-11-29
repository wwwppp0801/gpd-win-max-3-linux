# GPD Win Max 3 Linux

GPD Win Max 3（DMI `GPD` / `G1638-01`，AMD Ryzen AI MAX+ 395 "Strix Halo" + Radeon 8060S）在 Linux（Ubuntu 26.04 LTS / Linux 7.0+ / GNOME）下的**功耗控制工具**与**硬件适配文档**。

## 目录结构

```
.
├── gpd-tdp-control/                      # GTK4 + libadwaita 功耗墙（TDP）控制桌面应用
└── docs/
    ├── hardware-overview.md              # 硬件规格与 Linux 兼容性总览
    ├── fingerprint-realtek-2541-fe00.md  # 内置指纹识别（Realtek 2541:fe00）启用指南
    ├── audio-microphone.md               # 内置麦克风（ALC245）修复与 PipeWire 降噪
    ├── gpu-gtt-memory.md                 # Strix Halo 统一内存 / GTT 显存放大配置
    └── gnome-amdgpu-cursor.md            # GNOME 50 + amdgpu 硬件光标不可见规避方案
```

## 1. 功耗墙控制（`gpd-tdp-control`）

Linux 下调整 Strix Halo 功耗墙（TDP）的轻量桌面程序，对应 Windows 上 GPD Motion Assistant / Ryzen Controller 的用法：

- **预设与滑块**：25 W / 35 W / 45 W / 60 W / 80 W 五档预设，支持 15–110 W 自由调节
- **实现原理**：通过 `ryzenadj --stapm-limit/--slow-limit/--fast-limit` 写入 SMU 功耗限制，配合 `platform_profile`（`amd_pmf`）联动切换
- **免密提权**：GUI → polkit 动作 `org.gpd.tdp.apply` → 固定参数 root helper，日常调节无需输密码
- **开机/唤醒恢复**：内置 `gpd-tdp-boot.service` 与 `gpd-tdp-resume.service`
- **零第三方运行时依赖**：Python 3 + PyGObject（GTK4 + libadwaita）

```bash
cd gpd-tdp-control
sudo ./install.sh          # 安装 ryzenadj、helper、polkit 规则、systemd 单元与桌面图标
./run.sh                   # 开发模式直接运行
```

详细说明与安全须知见 [`gpd-tdp-control/README.md`](gpd-tdp-control/README.md)。

## 2. 硬件适配与调优文档

| 主题 | 状态 | 文档 |
| --- | --- | --- |
| 硬件规格与兼容总表 | 实测记录 | [`docs/hardware-overview.md`](docs/hardware-overview.md) |
| 指纹识别（Realtek `2541:fe00`） | 需给 `libfprint` 补 PID，已验证可用 | [`docs/fingerprint-realtek-2541-fe00.md`](docs/fingerprint-realtek-2541-fe00.md) |
| 内置麦克风（ALC245） | 需禁用 UCM 并开启 PipeWire 降噪 | [`docs/audio-microphone.md`](docs/audio-microphone.md) |
| GPU 显存 / GTT 放大 | 通过 `ttm.pages_limit` + BIOS 最小 carveout | [`docs/gpu-gtt-memory.md`](docs/gpu-gtt-memory.md) |
| GNOME 50 硬件光标不可见 | `MUTTER_DEBUG_DISABLE_HW_CURSORS=1` 绕过 | [`docs/gnome-amdgpu-cursor.md`](docs/gnome-amdgpu-cursor.md) |

## 许可

本项目采用 [MIT License](LICENSE) 开源。
