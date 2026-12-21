# Intel AX210 Wi-Fi 掉线死锁的缓解与免重启恢复

测试环境：GPD Win Max 3（Intel AX210，PCI ID `8086:2725`，驱动 `iwlwifi`），Ubuntu 26.04 / Linux 7.0。

## 现象

- 大流量下载（例如拉取几十 GB 的模型权重）时 Wi-Fi 突然断开，`dmesg` 可见：

```text
iwlwifi 0000:62:00.0: HW error
iwlwifi 0000:62:00.0: Failed to start RT ucode: -110
```

- 随后读取 `0000:62:00.0` 的 CSR 寄存器全部返回 `0x5A5A5A5A`（典型“总线已死”值），`modprobe -r` / `NetworkManager restart` 都无法恢复，只能重启。

## 持久化缓解配置

两处配置配合，关闭网卡电源管理与 PCIe ASPM / Clock PM：

`/etc/modprobe.d/iwlwifi-ax210-fix.conf`（重启后生效）：

```conf
options iwlwifi power_save=0 uapsd_disable=1
options iwlmvm power_scheme=1
```

`/etc/udev/rules.d/81-iwlwifi-no-pm.rules`（热插拔/重扫时生效）：

```udev
ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x2725", ATTR{power/control}="on", ATTR{link/l0s_aspm}="0", ATTR{link/l1_aspm}="0", ATTR{link/l1_1_aspm}="0", ATTR{link/l1_2_aspm}="0", ATTR{link/clkpm}="0"
```

写入后立即触发一次（不必重启）：

```bash
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=pci --action=change
sudo update-initramfs -u   # 可选：让 modprobe 配置在早期启动也生效
```

## 已经死锁时的免重启恢复

`scripts/reset-wifi-ax210.sh` 会依次卸载 `iwlmvm`/`iwlwifi`、从 PCIe 总线 remove 再 rescan、重新加载驱动并关闭该设备的 ASPM/省电，最后重启 NetworkManager：

```bash
sudo scripts/reset-wifi-ax210.sh
# 多网卡或设备地址变化时可手动指定：
sudo scripts/reset-wifi-ax210.sh 0000:62:00.0
```

脚本会自动按 `8086:2725` 在 `/sys/bus/pci/devices/*` 里查找网卡；执行后 `nmcli device status` 应重新出现 `wifi` 设备。

## 备注

- 日志里的 PCI 地址 `0000:62:00.0` 因机器/固件枚举顺序可能不同，脚本会自动检测。
- 长期稳定性仍取决于内核版本的 `iwlwifi` 修复；如新内核已解决，可移除上述配置再观察。
