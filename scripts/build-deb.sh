#!/usr/bin/env bash
# 构建 gpd-tdp-control .deb 安装包
# 用法：./scripts/build-deb.sh [version] [output_dir]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
SRC_DIR="$REPO_ROOT/gpd-tdp-control"
SHORT_SHA="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo 'nogit')"
VERSION="${1:-0.1.0+$(date -u +%Y%m%d).${SHORT_SHA}}"
OUT_DIR="${2:-$REPO_ROOT/dist}"

PKG_NAME="gpd-tdp-control"
ARCH="all"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

PKG_ROOT="$WORK_DIR/${PKG_NAME}_${VERSION}_${ARCH}"

# 1. 目录与核心文件（路径与 install.sh / polkit / systemd 保持一致）
install -D -m 0755 "$SRC_DIR/helper/gpd-tdp-helper" \
    "$PKG_ROOT/usr/local/libexec/gpd-tdp-helper"

install -d -m 0755 "$PKG_ROOT/usr/local/lib/gpd-tdp/gpd_tdp"
for f in "$SRC_DIR"/gpd_tdp/*.py; do
    install -m 0644 "$f" "$PKG_ROOT/usr/local/lib/gpd-tdp/gpd_tdp/"
done

install -d -m 0755 "$PKG_ROOT/usr/local/bin"
cat > "$PKG_ROOT/usr/local/bin/gpd-tdp-control" <<'EOF'
#!/bin/sh
export PYTHONPATH="/usr/local/lib/gpd-tdp${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m gpd_tdp "$@"
EOF
chmod 0755 "$PKG_ROOT/usr/local/bin/gpd-tdp-control"

install -D -m 0644 "$SRC_DIR/data/org.gpd.tdp.policy" \
    "$PKG_ROOT/usr/share/polkit-1/actions/org.gpd.tdp.policy"
install -D -m 0644 "$SRC_DIR/data/50-gpd-tdp.rules" \
    "$PKG_ROOT/usr/share/polkit-1/rules.d/50-gpd-tdp.rules"

install -D -m 0644 "$SRC_DIR/data/gpd-tdp-boot.service" \
    "$PKG_ROOT/etc/systemd/system/gpd-tdp-boot.service"
install -D -m 0644 "$SRC_DIR/data/gpd-tdp-resume.service" \
    "$PKG_ROOT/etc/systemd/system/gpd-tdp-resume.service"

install -D -m 0644 "$SRC_DIR/data/org.gpd.TdpControl.desktop" \
    "$PKG_ROOT/usr/local/share/applications/org.gpd.TdpControl.desktop"
install -D -m 0644 "$SRC_DIR/data/gpd-tdp-control.svg" \
    "$PKG_ROOT/usr/local/share/icons/hicolor/scalable/apps/gpd-tdp-control.svg"

# 2. DEBIAN 控制文件与维护脚本
install -d -m 0755 "$PKG_ROOT/DEBIAN"

cat > "$PKG_ROOT/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: GPD Win Max 3 Linux Contributors <noreply@github.com>
Depends: python3, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, polkitd | policykit-1
Homepage: https://github.com/wwwppp0801/gpd-win-max-3-linux
Description: GTK4 TDP control GUI for GPD Win Max 3 (AMD Strix Halo)
 Lightweight GTK4 + libadwaita desktop application for adjusting AMD Strix Halo
 TDP power limits via ryzenadj and platform_profile (amd_pmf), with polkit
 privilege separation and systemd boot/resume persistence.
EOF

cat > "$PKG_ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
mkdir -p /var/lib/gpd-tdp
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    systemctl daemon-reload || true
    if [ -f /var/lib/gpd-tdp/autostart ]; then
        systemctl enable gpd-tdp-boot.service gpd-tdp-resume.service || true
    fi
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/local/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/local/share/applications || true
fi
EOF
chmod 0755 "$PKG_ROOT/DEBIAN/postinst"

cat > "$PKG_ROOT/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
        systemctl disable --now gpd-tdp-boot.service gpd-tdp-resume.service >/dev/null 2>&1 || true
    fi
fi
EOF
chmod 0755 "$PKG_ROOT/DEBIAN/prerm"

# 3. 打包输出
mkdir -p "$OUT_DIR"
DEB_PATH="$OUT_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "$PKG_ROOT" "$DEB_PATH"

(cd "$OUT_DIR" && sha256sum "$(basename "$DEB_PATH")" > "$(basename "$DEB_PATH").sha256")
echo "Built: $DEB_PATH"
