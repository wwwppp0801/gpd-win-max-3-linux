# GPD Win Max 3 Linux

GPD Win Max 3（DMI `GPD` / `G1638-01`，AMD Ryzen AI MAX+ 395 "Strix Halo" + Radeon 8060S）在 Linux（Ubuntu 26.04 LTS / Linux 7.0+ / GNOME）下的**功耗控制工具**、**OLED 屏保**、**修复脚本**与**硬件适配文档**。

## 目录结构

```
.
├── gpd-tdp-control/                      # GTK4 + libadwaita 功耗墙（TDP）控制桌面应用
├── oled-saver/                           # GTK4 + GLES 着色器的 AMOLED 纯黑低发光屏保
├── scripts/
│   ├── build-deb.sh                      # 构建 gpd-tdp-control .deb
│   ├── reset-wifi-ax210.sh               # Intel AX210 Wi-Fi 死锁后免重启恢复
│   └── fix-gpu-perms.sh                  # amdgpu 驱动重置后修复 /dev/kfd 与 /dev/dri 权限
└── docs/
    ├── hardware-overview.md              # 硬件规格与 Linux 兼容性总览
    ├── fingerprint-realtek-2541-fe00.md  # 内置指纹识别（Realtek 2541:fe00）启用指南
    ├── audio-microphone.md               # 内置麦克风（ALC245）修复与 PipeWire 降噪
    ├── gpu-gtt-memory.md                 # Strix Halo 统一内存 / GTT 显存放大配置
    ├── gnome-amdgpu-cursor.md            # GNOME 50 + amdgpu 硬件光标不可见规避方案
    ├── wifi-ax210.md                     # Intel AX210 Wi-Fi 掉线死锁缓解与恢复
    ├── amdgpu-device-perms.md            # amdgpu 重置后 GPU 设备节点权限丢失修复
    └── strix-halo-local-llm.md           # Strix Halo 本地大模型 / 生图实测笔记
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

详细说明与安全须知见 [`gpd-tdp-control/README.md`](gpd-tdp-control/README.md)。CI 在 main 上自动构建 `.deb` 并发布 Release。

## 2. OLED 屏保（`oled-saver`）

面向 AMOLED 屏幕（如 Win Max 3 的 165 Hz AMOLED）的 GNOME Wayland 屏保：纯黑背景 + 少量漂移渐隐彗星/彩条 + 漫游文字，低发光占比。

- 动画全部由 OpenGL ES 3.0 着色器完成，单核 CPU 约 5%、GPU GFX 约 1.6%；常驻进程不加载图形栈，匿名内存约 15 MB
- D-Bus `IdleMonitor` 空闲触发、视频/演示时自动跳过、显示期间开勿扰
- 常驻后自动调暗；用户级安装，无需 sudo

```bash
cd oled-saver
./install.sh        # 安装到 ~/.local/bin 并加开机自启
oled-saver --preview
```

功能、配置项与已知限制见 [`oled-saver/README.md`](oled-saver/README.md)。

## 3. 硬件适配与调优文档

| 主题 | 状态 | 文档 |
| --- | --- | --- |
| 硬件规格与兼容总表 | 实测记录 | [`docs/hardware-overview.md`](docs/hardware-overview.md) |
| 指纹识别（Realtek `2541:fe00`） | 需给 `libfprint` 补 PID，已验证可用 | [`docs/fingerprint-realtek-2541-fe00.md`](docs/fingerprint-realtek-2541-fe00.md) |
| 内置麦克风（ALC245） | 需禁用 UCM 并开启 PipeWire 降噪 | [`docs/audio-microphone.md`](docs/audio-microphone.md) |
| GPU 显存 / GTT 放大 | 通过 `ttm.pages_limit` + BIOS 最小 carveout | [`docs/gpu-gtt-memory.md`](docs/gpu-gtt-memory.md) |
| GNOME 50 硬件光标不可见 | `MUTTER_DEBUG_DISABLE_HW_CURSORS=1` 绕过 | [`docs/gnome-amdgpu-cursor.md`](docs/gnome-amdgpu-cursor.md) |
| Intel AX210 Wi-Fi 掉线死锁 | 关闭省电/ASPM + `scripts/reset-wifi-ax210.sh` 免重启恢复 | [`docs/wifi-ax210.md`](docs/wifi-ax210.md) |
| amdgpu 重置后 GPU 权限丢失 | udev `uaccess` 规则 + `scripts/fix-gpu-perms.sh` | [`docs/amdgpu-device-perms.md`](docs/amdgpu-device-perms.md) |
| 本地大模型 / 生图 | llama.cpp Vulkan、Strata、ComfyUI ROCm 实测与踩坑 | [`docs/strix-halo-local-llm.md`](docs/strix-halo-local-llm.md) |

## 4. 配套工具：手柄当鼠标键盘（`ubuntu-pad-companion`）

Win Max 3 自带手柄，掌机模式下用 [`ubuntu-pad-companion`](https://github.com/wwwppp0801/ubuntu-pad-companion) 把手柄映射成鼠标/键盘（`evdev` 读取 + `uinput` 输出，适配 GNOME Wayland / X11）：左摇杆鼠标、右摇杆滚轮、ABXY/肩键/十字键映射、Back+Start 暂停恢复，提供 GTK4 界面、托盘与 systemd 用户服务，打包为 deb 并在 [pad.wangp.org](https://pad.wangp.org) 提供下载。

```bash
# 从下载页获取 deb 后
sudo apt install ./ubuntu-pad-companion_*.deb
```

## 许可

本项目采用 [MIT License](LICENSE) 开源。
