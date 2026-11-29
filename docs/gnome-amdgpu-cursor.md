# GNOME 50 + amdgpu 硬件光标不可见规避方案

## 现象

在 Wayland 会话（GNOME Shell 50 / mutter 50 + Linux 7.0 `amdgpu`）下，外接 4K 显示器并开启分数缩放（例如 1.5x）或禁用内屏 `eDP-1` 时，鼠标指针可能完全不可见，但移动与点击事件均正常。

日志中可见 KMS 原子提交报错：

```text
gnome-shell: Cursor update failed: drmModeAtomicCommit: Invalid argument
gnome-shell: maybe_update_cursor_plane: assertion 'crtc_state_impl' failed
```

## 规避方案（启用软件光标）

为 `org.gnome.Shell@ubuntu.service`（或对应发行版的 `org.gnome.Shell@wayland.service`）添加 systemd user drop-in：

```bash
mkdir -p ~/.config/systemd/user/org.gnome.Shell@ubuntu.service.d
cat <<'EOF' > ~/.config/systemd/user/org.gnome.Shell@ubuntu.service.d/90-software-cursor.conf
[Service]
Environment=MUTTER_DEBUG_DISABLE_HW_CURSORS=1
EOF

systemctl --user daemon-reload
```

注销并重新登录 Wayland 会话即可恢复可见光标。

## 回滚方式

后续内核或 mutter 修复该问题后，删除 `90-software-cursor.conf` 并执行 `systemctl --user daemon-reload`，重新登录即可恢复硬件光标。
