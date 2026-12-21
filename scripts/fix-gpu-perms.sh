#!/usr/bin/env bash
# 修复 amdgpu 驱动重置后 /dev/kfd 与 /dev/dri/* 的权限
# 背景：amdgpu 驱动 fini/reset 重建设备节点为 root:render，
#       普通用户不在 render/video 组或节点缺少 ACL → 新进程 open() EACCES
#       → ROCm/torch 看到 0 个 GPU。
# 用法：bash scripts/fix-gpu-perms.sh
set -euo pipefail

TARGET_USER="${SUDO_USER:-${USER:-$(id -un)}}"

if [[ $EUID -ne 0 ]]; then
  exec sudo -E bash "$0" "$@"
fi

echo "[1/4] 将 ${TARGET_USER} 加入 render、video 组（下次登录或 newgrp 后生效）..."
usermod -aG render,video "${TARGET_USER}"

echo "[2/4] 立即给当前设备节点补 ACL..."
for node in /dev/kfd /dev/dri/renderD* /dev/dri/card*; do
  [[ -e "$node" ]] && setfacl -m "u:${TARGET_USER}:rw" "$node" || true
done

echo "[3/4] 安装持久化 udev 规则：以后节点重建时给登录会话用户加 uaccess ACL..."
cat > /etc/udev/rules.d/99-gpu-perms.rules <<'EOF'
KERNEL=="kfd", TAG+="uaccess"
KERNEL=="renderD*", TAG+="uaccess"
KERNEL=="card*", TAG+="uaccess"
EOF

echo "[4/4] 重新加载 udev 并触发 DRM 子系统..."
udevadm control --reload
udevadm trigger --subsystem-match=drm --action=change

echo "== after fix =="
ls -l /dev/kfd /dev/dri/ 2>/dev/null || true
su -s /bin/sh "${TARGET_USER}" -c \
  "python3 -c \"import os; print({f: os.access(f, os.R_OK | os.W_OK) for f in ['/dev/kfd', '/dev/dri/renderD128'] if os.path.exists(f)})\""
