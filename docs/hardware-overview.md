# GPD Win Max 3 硬件规格与 Linux 兼容总览

测试环境参考：Ubuntu 26.04.1 LTS，Linux 内核 7.0.0（x86_64），GNOME 50（Wayland）。

## 核心硬件

| 项目 | 规格 |
| --- | --- |
| 设备型号 | GPD Win Max 3（DMI `GPD` / `G1638-01`） |
| CPU | AMD Ryzen AI MAX+ 395 "Strix Halo"（16C/32T，Zen 5，AVX-512 / AVX-VNNI） |
| iGPU | AMD Radeon 8060S（`gfx1151`，RDNA 3.5） |
| 内存 | 统一内存（如 128 GiB 物理内存，BIOS 默认划出 32 GiB VRAM carveout） |
| Wi-Fi / 蓝牙 | Intel AX210（`8087:0032` 蓝牙） |
| 摄像头 | SunplusIT Integrated Camera（`1e08:520b`） |
| 音频 | AMD Ryzen HD Audio（ALC245 Analog + ACP PDM Digital Mic） |
| 指纹识别 | Realtek USB2.0 Finger Print Bridge（`2541:fe00`，MOC 传感器） |

## 兼容状态速查

- **CPU / GPU / ROCm / Vulkan**：内核 7.0 + `amdgpu` 开箱可用，`/dev/dri/renderD128` 与 `/dev/kfd` 正常暴露；如需跑大模型可参考 [`gpu-gtt-memory.md`](gpu-gtt-memory.md) 调大 GTT 上限与 [`strix-halo-local-llm.md`](strix-halo-local-llm.md) 的实测笔记。驱动重置后设备节点权限丢失的修复见 [`amdgpu-device-perms.md`](amdgpu-device-perms.md)。
- **Wi-Fi（Intel AX210）**：大流量下载时可能触发 `HW error` / `RT ucode: -110` 死锁，关闭省电/ASPM 并保留免重启恢复脚本，见 [`wifi-ax210.md`](wifi-ax210.md)。
- **OLED 屏幕**：可配合同仓库的 [`oled-saver`](../oled-saver/) 屏保降低静态发光面积；掌机模式可用 [ubuntu-pad-companion](https://github.com/wwwppp0801/ubuntu-pad-companion) 把手柄映射为鼠标键盘。
- **功耗控制（TDP）**：使用本仓库 [`gpd-tdp-control`](../gpd-tdp-control/) 通过 `ryzenadj` + `amd_pmf` 控制。
- **指纹识别**：`libfprint 1.95.1` 尚未收录 `2541:fe00`，在 `realtek` 驱动 `id_table` 补充 PID 后完全可用，见 [`fingerprint-realtek-2541-fe00.md`](fingerprint-realtek-2541-fe00.md)。
- **内置麦克风**：默认 UCM 配置会把模拟麦克风误标为不可用，且默认数字麦克风存在直流偏置无声问题；禁用 UCM 并开启 PipeWire WebRTC 降噪后正常，见 [`audio-microphone.md`](audio-microphone.md)。
- **外接 4K 显示器光标**：GNOME 50 + `amdgpu` 在部分分数缩放/禁用内屏场景下可能触发硬件光标不可见，见 [`gnome-amdgpu-cursor.md`](gnome-amdgpu-cursor.md)。
