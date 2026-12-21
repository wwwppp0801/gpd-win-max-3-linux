#!/usr/bin/env bash
# 免重启恢复 Intel AX210 (8086:2725) Wi-Fi 掉线死锁
# 现象：大流量下载时 iwlwifi 报 HW error / Failed to start RT ucode: -110，
#       寄存器读出 0x5A5A5A5A，无法软恢复，只能卸载重扫 PCIe。
# 用法：sudo scripts/reset-wifi-ax210.sh [PCI_ADDR]
set -euo pipefail

WIFI_PCI_ID="8086:2725"
PCI_ADDR="${1:-}"

if [[ $EUID -ne 0 ]]; then
  echo "请使用 sudo 运行：sudo $0 [PCI_ADDR]" >&2
  exit 1
fi

if [[ -z "$PCI_ADDR" ]]; then
  for dev in /sys/bus/pci/devices/*; do
    [[ -r "$dev/vendor" && -r "$dev/device" ]] || continue
    vendor="$(cat "$dev/vendor" 2>/dev/null || true)"
    device="$(cat "$dev/device" 2>/dev/null || true)"
    if [[ "${vendor#0x}:${device#0x}" == "$WIFI_PCI_ID" ]]; then
      PCI_ADDR="$(basename "$dev")"
      break
    fi
  done
fi

if [[ -z "$PCI_ADDR" ]]; then
  echo "未找到 ${WIFI_PCI_ID} 网卡（可用 PCI_ADDR 参数手动指定，如 0000:62:00.0）" >&2
  exit 1
fi
echo "目标设备: ${PCI_ADDR}"

echo "[1/5] 卸载 iwlwifi 驱动模块..."
modprobe -r iwlmvm iwlwifi 2>/dev/null || true

if [[ -e "/sys/bus/pci/devices/${PCI_ADDR}/remove" ]]; then
  echo "[2/5] 移除 PCIe 设备 ${PCI_ADDR}..."
  echo 1 > "/sys/bus/pci/devices/${PCI_ADDR}/remove"
  sleep 2
else
  echo "[2/5] 设备 ${PCI_ADDR} 当前不在总线中，跳过 remove"
fi

echo "[3/5] 重新扫描 PCIe 总线..."
echo 1 > /sys/bus/pci/rescan
sleep 2

echo "[4/5] 加载 iwlwifi 并关闭 ${PCI_ADDR} 的 PCIe ASPM/省电..."
modprobe iwlwifi || true
sleep 1
if [[ -d "/sys/bus/pci/devices/${PCI_ADDR}" ]]; then
  for f in "/sys/bus/pci/devices/${PCI_ADDR}"/link/*; do
    [[ -w "$f" ]] && echo 0 > "$f" 2>/dev/null || true
  done
  [[ -w "/sys/bus/pci/devices/${PCI_ADDR}/power/control" ]] && \
    echo on > "/sys/bus/pci/devices/${PCI_ADDR}/power/control" || true
fi

echo "[5/5] 重启 NetworkManager 并检查网卡状态..."
systemctl restart NetworkManager
sleep 2
nmcli device status
