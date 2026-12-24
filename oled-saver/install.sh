#!/usr/bin/env bash
# 用户级幂等安装脚本（绝不使用 sudo）
set -euo pipefail

if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
  echo "错误：oled-saver 是用户级工具，请不要使用 sudo 运行 install.sh。" >&2
  exit 1
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
SHARE_DIR="${HOME}/.local/share/oled-saver"
AUTOSTART_DIR="${HOME}/.config/autostart"

BIN_TARGET="${BIN_DIR}/oled-saver"
AUTOSTART_TARGET="${AUTOSTART_DIR}/oled-saver.desktop"
CONFIG_DIR="${HOME}/.config/oled-saver"
CONFIG_TARGET="${CONFIG_DIR}/config.json"

DRY_RUN=0
UNINSTALL=0
RESET_CONFIG=0

usage() {
  cat <<EOF
用法: ./install.sh [--dry-run] [--uninstall] [--reset-config]

  --dry-run       仅打印将要执行的操作，不修改文件系统
  --uninstall     卸载已安装的程序、入口脚本与开机自启项（保留 ~/.config/oled-saver/config.json）
  --reset-config  用仓库内的 config.json 覆盖用户配置（默认只在缺失时安装）
EOF
}

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --reset-config) RESET_CONFIG=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    "$@"
  fi
}

if [[ "$UNINSTALL" -eq 1 ]]; then
  echo "卸载 oled-saver..."
  run_cmd rm -f "${BIN_TARGET}" "${AUTOSTART_TARGET}"
  run_cmd rm -rf "${SHARE_DIR}"
  echo "卸载完成（配置文件 ~/.config/oled-saver/config.json 已保留）。"
  exit 0
fi

echo "安装 oled-saver 到用户目录..."
run_cmd mkdir -p "${BIN_DIR}" "${SHARE_DIR}" "${AUTOSTART_DIR}" "${CONFIG_DIR}"
run_cmd rm -rf "${SHARE_DIR}/oled_saver"
run_cmd cp -a "${SCRIPT_DIR}/oled_saver" "${SHARE_DIR}/oled_saver"
run_cmd rm -rf "${SHARE_DIR}/oled_saver/__pycache__"
run_cmd install -m 0755 "${SCRIPT_DIR}/bin/oled-saver" "${BIN_TARGET}"

if [[ -f "${CONFIG_TARGET}" && "${RESET_CONFIG}" -eq 0 ]]; then
  echo "保留现有配置: ${CONFIG_TARGET}（如需用仓库默认值覆盖，加 --reset-config）"
else
  run_cmd install -m 0644 "${SCRIPT_DIR}/config.json" "${CONFIG_TARGET}"
fi

DESKTOP_CONTENT="[Desktop Entry]
Type=Application
Name=OLED Saver
Comment=OLED 友好纯黑低占比动画屏保
Exec=${BIN_TARGET}
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
OnlyShowIn=GNOME;
"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] 写入 ${AUTOSTART_TARGET}"
  printf '%s\n' "${DESKTOP_CONTENT}"
else
  printf '%s' "${DESKTOP_CONTENT}" > "${AUTOSTART_TARGET}"
fi

echo "安装完成："
echo "  入口命令: ${BIN_TARGET}"
echo "  代码目录: ${SHARE_DIR}/oled_saver"
echo "  配置文件: ${CONFIG_TARGET}"
echo "  开机自启: ${AUTOSTART_TARGET}"
