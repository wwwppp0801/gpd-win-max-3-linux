#!/usr/bin/env bash
# GPD 功耗控制 安装脚本（需 root）。幂等，可重复执行。
#
#   sudo ./install.sh                 安装 / 更新
#   sudo ./install.sh --dry-run       只打印将执行的动作，不做任何修改
#   sudo ./install.sh --no-ryzenadj   跳过 RyzenAdj 编译（只装 GUI/helper/polkit/systemd）
#   sudo ./install.sh --patch-pmtable 编译时放宽 PM 表长度检查（Strix Halo, RyzenAdj #363）
#   sudo ./install.sh --rebuild       即使已装同版本也重新编译 RyzenAdj
#   sudo ./install.sh --uninstall     卸载
set -euo pipefail

RYZENADJ_REPO="https://github.com/FlyGoat/RyzenAdj.git"
RYZENADJ_TAG="v0.17.0"
APT_PKGS=(cmake build-essential libpci-dev libpciaccess-dev git)

PREFIX=/usr/local
LIB_DIR=$PREFIX/lib/gpd-tdp
HELPER=$PREFIX/libexec/gpd-tdp-helper
LAUNCHER=$PREFIX/bin/gpd-tdp-control
RYZENADJ_BIN=$PREFIX/bin/ryzenadj
DESKTOP_FILE=$PREFIX/share/applications/org.gpd.TdpControl.desktop
LEGACY_DESKTOP_FILE=$PREFIX/share/applications/gpd-tdp-control.desktop
ICON_FILE=$PREFIX/share/icons/hicolor/scalable/apps/gpd-tdp-control.svg
POLKIT_ACTION=/usr/share/polkit-1/actions/org.gpd.tdp.policy
POLKIT_RULE=/usr/share/polkit-1/rules.d/50-gpd-tdp.rules
UNIT_DIR=/etc/systemd/system
UNITS=(gpd-tdp-boot.service gpd-tdp-resume.service)
STATE_DIR=/var/lib/gpd-tdp
RYZENADJ_MARKER=$STATE_DIR/ryzenadj.build
DESKTOP_COPY_NAME="GPD功耗控制.desktop"

SRC_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"

DRY_RUN=0 UNINSTALL=0 NO_RYZENADJ=0 PATCH_PMTABLE=0 REBUILD=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --no-ryzenadj) NO_RYZENADJ=1 ;;
        --patch-pmtable) PATCH_PMTABLE=1 ;;
        --rebuild) REBUILD=1 ;;
        -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数：$arg（见 --help）" >&2; exit 2 ;;
    esac
done

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m警告：\033[0m%s\n' "$*" >&2; }
die()  { printf '\033[1;31m错误：\033[0m%s\n' "$*" >&2; exit 1; }

run() {
    if (( DRY_RUN )); then
        printf '[dry-run] %s\n' "$(printf '%q ' "$@")"
    else
        "$@"
    fi
}

if (( ! DRY_RUN )) && [[ $EUID -ne 0 ]]; then
    die "请用 sudo 运行：sudo $0 $*"
fi

# The desktop shortcut goes to the invoking (non-root) user's desktop.
TARGET_USER="${SUDO_USER:-}"
if [[ -z "$TARGET_USER" || "$TARGET_USER" == root ]]; then
    TARGET_USER="$(logname 2>/dev/null || true)"
fi
[[ "$TARGET_USER" == root ]] && TARGET_USER=""
if [[ -z "$TARGET_USER" && $EUID -ne 0 ]]; then
    TARGET_USER="$(id -un)"
fi
TARGET_HOME="" TARGET_UID=""
if [[ -n "$TARGET_USER" ]]; then
    TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
    TARGET_UID="$(id -u "$TARGET_USER")"
fi

as_user() {
    if [[ $EUID -eq 0 ]]; then
        run sudo -u "$TARGET_USER" env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$TARGET_UID/bus" "$@"
    else
        run "$@"
    fi
}

user_desktop_dir() {
    local d=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        if [[ $EUID -eq 0 ]]; then
            d="$(sudo -u "$TARGET_USER" env HOME="$TARGET_HOME" xdg-user-dir DESKTOP 2>/dev/null || true)"
        else
            d="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
        fi
    fi
    if [[ -z "$d" || "$d" == "$TARGET_HOME" || ! -d "$d" ]]; then
        for cand in "$TARGET_HOME/桌面" "$TARGET_HOME/Desktop"; do
            [[ -d "$cand" ]] && { d="$cand"; break; }
        done
    fi
    [[ -d "$d" && "$d" != "$TARGET_HOME" ]] && printf '%s' "$d"
}

# ---------------------------------------------------------------- uninstall
do_uninstall() {
    log "停用 systemd 单元"
    for u in "${UNITS[@]}"; do
        if [[ -f "$UNIT_DIR/$u" ]]; then
            run systemctl disable "$u" || true
            run rm -f "$UNIT_DIR/$u"
        fi
    done
    run systemctl daemon-reload || true

    if [[ -f "$RYZENADJ_MARKER" ]]; then
        log "删除本脚本安装的 ryzenadj"
        run rm -f "$RYZENADJ_BIN"
    elif [[ -e "$RYZENADJ_BIN" ]]; then
        warn "$RYZENADJ_BIN 不是本脚本安装的，保留"
    fi

    log "删除程序文件"
    run rm -rf "$LIB_DIR"
    run rm -f "$HELPER" "$LAUNCHER" "$DESKTOP_FILE" "$LEGACY_DESKTOP_FILE" "$ICON_FILE" "$POLKIT_ACTION" "$POLKIT_RULE"
    run rm -rf "$STATE_DIR"
    if [[ -n "$TARGET_USER" ]]; then
        local desk; desk="$(user_desktop_dir || true)"
        [[ -n "$desk" && -f "$desk/$DESKTOP_COPY_NAME" ]] && run rm -f "$desk/$DESKTOP_COPY_NAME"
    fi
    command -v update-desktop-database >/dev/null && run update-desktop-database -q "$PREFIX/share/applications" || true
    command -v gtk-update-icon-cache >/dev/null && run gtk-update-icon-cache -q -t -f "$PREFIX/share/icons/hicolor" || true
    log "卸载完成（apt 安装的编译依赖未删除）"
}

# ---------------------------------------------------------------- ryzenadj
ensure_build_deps() {
    local missing=()
    for p in "${APT_PKGS[@]}"; do
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || missing+=("$p")
    done
    if (( ${#missing[@]} == 0 )); then
        log "编译依赖已齐全"
        return 0
    fi
    log "安装编译依赖：${missing[*]}"
    run apt-get update || return 1
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}" || return 1
}

ryzenadj_build_id() { echo "$RYZENADJ_TAG patch-pmtable=$PATCH_PMTABLE"; }

ryzenadj_up_to_date() {
    [[ -x "$RYZENADJ_BIN" && -f "$RYZENADJ_MARKER" ]] && [[ "$(cat "$RYZENADJ_MARKER")" == "$(ryzenadj_build_id)" ]]
}

patch_pmtable() {
    local f="$1/lib/linux/osdep_linux_smu_kernel_module.c"
    log "应用 PM 表补丁：$f"
    # Only fail when ryzen_smu's table is smaller than what ryzenadj wants; Strix Halo's is larger.
    run sed -i 's/if (obj->access.kmod.pm_table_size != size) {/if (obj->access.kmod.pm_table_size < size) {/' "$f" || return 1
    if (( ! DRY_RUN )) && ! grep -q 'pm_table_size < size' "$f"; then
        warn "PM 表补丁未命中（上游代码已变化？）"
        return 1
    fi
}

fetch_ryzenadj_src() {
    local dest="$1" tgz
    # 走代理时 git 的 GnuTLS 握手经常被重置，退回 codeload 源码包（curl 更稳）。
    if run git clone --depth 1 --branch "$RYZENADJ_TAG" "$RYZENADJ_REPO" "$dest"; then
        return 0
    fi
    warn "git clone 失败，改用源码包下载"
    tgz="$(dirname "$dest")/ryzenadj-$RYZENADJ_TAG.tar.gz"
    run curl -fL --retry 3 --retry-delay 2 --connect-timeout 15 -o "$tgz" \
        "https://codeload.github.com/FlyGoat/RyzenAdj/tar.gz/refs/tags/$RYZENADJ_TAG" || return 1
    run mkdir -p "$dest" || return 1
    run tar -xzf "$tgz" -C "$dest" --strip-components=1 || return 1
    run rm -f "$tgz" || true
}

build_ryzenadj() {
    # errexit is suspended inside `if build_ryzenadj`, so every step checks explicitly.
    ensure_build_deps || { warn "安装编译依赖失败"; return 1; }
    local tmp
    if (( DRY_RUN )); then tmp=/tmp/gpd-tdp-build.XXXXXX; else tmp="$(mktemp -d /tmp/gpd-tdp-build.XXXXXX)" || return 1; fi
    log "编译 RyzenAdj $RYZENADJ_TAG 于 $tmp"
    fetch_ryzenadj_src "$tmp/RyzenAdj" || return 1
    if (( PATCH_PMTABLE )); then
        patch_pmtable "$tmp/RyzenAdj" || return 1
    fi
    run cmake -S "$tmp/RyzenAdj" -B "$tmp/RyzenAdj/build" -DCMAKE_BUILD_TYPE=Release || return 1
    run cmake --build "$tmp/RyzenAdj/build" --target ryzenadj -j"$(nproc)" || return 1
    run install -D -m 0755 "$tmp/RyzenAdj/build/ryzenadj" "$RYZENADJ_BIN" || return 1
    run install -d -m 0755 "$STATE_DIR" || return 1
    if (( DRY_RUN )); then
        printf '[dry-run] echo %q > %q\n' "$(ryzenadj_build_id)" "$RYZENADJ_MARKER"
    else
        ryzenadj_build_id > "$RYZENADJ_MARKER"
        rm -f "$STATE_DIR/caps.json"
    fi
    (( DRY_RUN )) || rm -rf "$tmp"
    return 0
}

verify_ryzenadj() {
    (( DRY_RUN )) && { printf '[dry-run] %s --help\n' "$RYZENADJ_BIN"; return 0; }
    if "$RYZENADJ_BIN" --help 2>&1 | grep -q -- '--stapm-limit'; then
        log "ryzenadj --help 正常"
    else
        warn "ryzenadj --help 输出异常"
        return 1
    fi
    if "$RYZENADJ_BIN" -i >/dev/null 2>&1; then
        log "ryzenadj -i 可读取 PM 表"
    else
        warn "ryzenadj -i 读取失败（Strix Halo 常见，不影响写入功耗限制；可试 --patch-pmtable）"
    fi
}

# ---------------------------------------------------------------- app
install_app() {
    log "安装 helper → $HELPER"
    run install -D -m 0755 "$SRC_DIR/helper/gpd-tdp-helper" "$HELPER"

    log "安装 GUI → $LIB_DIR"
    run rm -rf "$LIB_DIR/gpd_tdp"
    run install -d -m 0755 "$LIB_DIR/gpd_tdp"
    for f in "$SRC_DIR"/gpd_tdp/*.py; do
        run install -m 0644 "$f" "$LIB_DIR/gpd_tdp/"
    done
    if (( DRY_RUN )); then
        printf '[dry-run] write launcher %q\n' "$LAUNCHER"
    else
        install -d -m 0755 "$(dirname "$LAUNCHER")"
        cat > "$LAUNCHER" <<EOF
#!/bin/sh
export PYTHONPATH="$LIB_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m gpd_tdp "\$@"
EOF
        chmod 0755 "$LAUNCHER"
    fi

    log "安装 polkit 策略与规则"
    run install -D -m 0644 "$SRC_DIR/data/org.gpd.tdp.policy" "$POLKIT_ACTION"
    run install -D -m 0644 "$SRC_DIR/data/50-gpd-tdp.rules" "$POLKIT_RULE"

    log "安装 systemd 单元"
    for u in "${UNITS[@]}"; do
        run install -D -m 0644 "$SRC_DIR/data/$u" "$UNIT_DIR/$u"
    done
    run install -d -m 0755 "$STATE_DIR"
    run systemctl daemon-reload
    if [[ -f "$STATE_DIR/autostart" ]]; then
        run systemctl enable "${UNITS[@]}"
    fi

    log "安装图标与桌面入口"
    run install -D -m 0644 "$SRC_DIR/data/gpd-tdp-control.svg" "$ICON_FILE"
    run rm -f "$LEGACY_DESKTOP_FILE"
    run install -D -m 0644 "$SRC_DIR/data/org.gpd.TdpControl.desktop" "$DESKTOP_FILE"
    command -v gtk-update-icon-cache >/dev/null && run gtk-update-icon-cache -q -t -f "$PREFIX/share/icons/hicolor" || true
    command -v update-desktop-database >/dev/null && run update-desktop-database -q "$PREFIX/share/applications" || true

    if [[ -z "$TARGET_USER" ]]; then
        warn "无法确定桌面用户（请用 sudo 运行），跳过桌面快捷方式"
        return 0
    fi
    local desk; desk="$(user_desktop_dir || true)"
    if [[ -z "$desk" ]]; then
        warn "未找到 $TARGET_USER 的桌面目录，跳过桌面快捷方式"
        return 0
    fi
    local dst="$desk/$DESKTOP_COPY_NAME"
    log "桌面快捷方式 → $dst"
    run install -m 0755 -o "$TARGET_USER" -g "$(id -gn "$TARGET_USER")" "$SRC_DIR/data/org.gpd.TdpControl.desktop" "$dst"
    as_user gio set "$dst" metadata::trusted true || warn "gio set metadata::trusted 失败（首次双击时选“允许启动”即可）"
}

# ---------------------------------------------------------------- main
(( DRY_RUN )) && log "dry-run 模式：不会修改系统"

if (( UNINSTALL )); then
    do_uninstall
    exit 0
fi

for f in helper/gpd-tdp-helper gpd_tdp/app.py data/org.gpd.tdp.policy data/50-gpd-tdp.rules \
         data/gpd-tdp-boot.service data/gpd-tdp-resume.service data/org.gpd.TdpControl.desktop data/gpd-tdp-control.svg; do
    [[ -f "$SRC_DIR/$f" ]] || die "缺少源文件 $SRC_DIR/$f"
done

RYZ_OK=1
if (( NO_RYZENADJ )); then
    log "跳过 RyzenAdj（--no-ryzenadj）"
    [[ -x "$RYZENADJ_BIN" ]] || RYZ_OK=0
elif ryzenadj_up_to_date && (( ! REBUILD )); then
    log "ryzenadj 已是 $(ryzenadj_build_id)，跳过编译（--rebuild 可强制）"
else
    if ! build_ryzenadj; then
        RYZ_OK=0
        warn "RyzenAdj 编译/安装失败；GUI 仍会安装，可调整系统配置，但无法改功耗上限"
    fi
fi
if (( RYZ_OK )) && { (( DRY_RUN )) || [[ -x "$RYZENADJ_BIN" ]]; }; then
    verify_ryzenadj || true
fi

install_app

log "完成。从应用菜单或桌面打开「GPD 功耗控制」，或运行 $LAUNCHER"
(( RYZ_OK )) || warn "ryzenadj 不可用：修复后重新运行 sudo $0"
