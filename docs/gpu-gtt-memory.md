# Strix Halo 统一内存 / GTT 显存放大配置

AMD Ryzen AI MAX+ 395（Strix Halo）采用 CPU/GPU 统一内存架构。Linux 默认仅允许 GTT 借用约一半系统内存（例如 128 GiB 物理内存 + 32 GiB BIOS carveout 时，默认 GTT 约 46 GiB，合计 ~78 GiB）。

在统一内存架构下，GTT 与 BIOS 划出的专用 VRAM（carveout）几乎无性能差异；将 BIOS carveout 调到最小并提高 `ttm.pages_limit`，既能把显存上限放大到 100–112 GiB 跑本地大模型，又能让未使用的内存动态归还系统。

## 1. BIOS 设置

进入 UEFI BIOS，将 `UMA Frame Buffer Size` 设为最小档（如 `512MB` 或 `1GB`）。

## 2. 调整内核参数（`ttm.pages_limit`）

`ttm.pages_limit` 单位为 4 KiB 页（是上限而非预留，不会开机立刻占满）。以下以 128 GiB 物理内存为例：

| 档位 | `ttm.pages_limit` | `amdgpu.gttsize`（MiB，兼容旧软件） | 说明 |
| --- | --- | --- | --- |
| 100 GiB（稳妥） | `26214400` | `102400` | 给桌面留足余量 |
| 108 GiB（保守） | `28311552` | `110592` | 兼顾桌面与大模型 |
| 112 GiB（推荐上限） | `29360128` | `114688` | 桌面留约 10–15 GiB |
| 120 GiB（无桌面） | `31457280` | `122880` | 不建议在桌面环境使用 |

### 方式 A：通过 GRUB（推荐）

编辑 `/etc/default/grub`，在 `GRUB_CMDLINE_LINUX_DEFAULT` 中追加（以 100 GiB 为例）：

```text
ttm.pages_limit=26214400 amdgpu.gttsize=102400
```

更新引导并重启：

```bash
sudo update-grub
sudo reboot
```

### 方式 B：通过 `modprobe.d`

创建 `/etc/modprobe.d/amdgpu-gtt.conf`：

```conf
options ttm pages_limit=26214400
options amdgpu gttsize=102400
```

由于 `amdgpu` 与 `ttm` 位于 initramfs 中，**必须**更新 initramfs 后重启：

```bash
sudo update-initramfs -u
sudo reboot
```

## 3. 验证

```bash
sudo dmesg | grep "amdgpu.*memory"
cat /sys/class/drm/card*/device/mem_info_gtt_total
```

> 说明：`amd_iommu=off` 可略微提升内存读带宽，但会关闭 NPU（`/dev/accel/accel0`）、USB4 DMA 保护与中断重映射，有虚拟机或雷电/USB4 外设需求时不建议关闭。
