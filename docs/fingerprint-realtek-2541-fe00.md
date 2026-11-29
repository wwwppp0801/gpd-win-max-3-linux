# 内置指纹识别（Realtek `2541:fe00`）启用指南

GPD Win Max 3 内置的指纹模块 USB ID 为：

```text
ID 2541:fe00 Generic Realtek USB2.0 Finger Print Bridge
```

它属于标准 Realtek MOC（Match-on-Chip）指纹桥接器（4 端点 Vendor Specific），与 `libfprint` 已支持的 `2541:fa03` 使用完全相同的 `realtek` 驱动协议，只是上游 `libfprint 1.95.1` 的 `id_table` 尚未收录 `2541:fe00`，因此开箱运行 `fprintd-list $USER` 会提示 `No devices available`。

## 1. 安装编译依赖

以 Ubuntu 26.04 为例：

```bash
sudo apt-get update
sudo apt-get install -y \
  git gcc meson ninja-build pkg-config \
  libglib2.0-dev libgusb-dev libgudev-1.0-dev libpixman-1-dev libnss3-dev \
  fprintd libpam-fprintd
```

## 2. 给 `libfprint` 补充 `2541:fe00` 并编译

```bash
git clone --depth=1 https://gitlab.freedesktop.org/libfprint/libfprint.git /tmp/libfprint
cd /tmp/libfprint
```

编辑 `libfprint/drivers/realtek/realtek.c`，在 `id_table` 中新增一行 `{ .vid = 0x2541, .pid = 0xfe00, },`：

```c
static const FpIdEntry id_table[] = {
  { .vid = 0x0bda,  .pid = 0x5813,  },
  { .vid = 0x0bda,  .pid = 0x5816,  },
  { .vid = 0x2541,  .pid = 0xfa03,  },
  { .vid = 0x2541,  .pid = 0xfe00,  },
  { .vid = 0x3274,  .pid = 0x9003,  },
  { .vid = 0,  .pid = 0,  .driver_data = 0 },   /* terminating entry */
};
```

仅编译 `realtek` 驱动（几秒即可完成）：

```bash
meson setup build \
  -Ddrivers=realtek \
  -Ddoc=false \
  -Dgtk-examples=false \
  -Dintrospection=false \
  -Dinstalled-tests=false \
  -Dudev_rules=disabled \
  -Dudev_hwdb=disabled

ninja -C build
```

## 3. 无侵入安装到 `/usr/local/lib/`

不覆盖系统 `dpkg` 管理的 `/usr/lib/x86_64-linux-gnu/libfprint-2.so.2.0.0`，而是安装到优先级更高的 `/usr/local/lib/`，方便随时回滚：

```bash
sudo install -m 644 build/libfprint/libfprint-2.so.2.0.0 /usr/local/lib/libfprint-2.so.2.0.0
sudo ln -sf libfprint-2.so.2.0.0 /usr/local/lib/libfprint-2.so.2

# 添加 USB 自动挂起规则
printf 'SUBSYSTEM=="usb", ATTRS{idVendor}=="2541", ATTRS{idProduct}=="fe00", TEST=="power/control", ATTR{power/control}="auto"\n' \
  | sudo tee /etc/udev/rules.d/60-libfprint-2541-fe00.rules >/dev/null

sudo ldconfig
sudo udevadm control --reload-rules
sudo systemctl restart fprintd
```

验证系统 `fprintd` 已加载新库并识别到设备：

```bash
ldd /usr/libexec/fprintd | grep fprint
# 期望指向 /usr/local/lib/libfprint-2.so.2

fprintd-list "$USER"
# 期望输出：Using device /net/reactivated/Fprint/Device/0
```

## 4. 启用 PAM 指纹认证与录入指纹

```bash
sudo pam-auth-update --enable fprintd
```

> **踩坑提示**：GNOME「设置 → 系统 → 用户 → 指纹登录」弹窗打开期间可能会持有设备锁（导致 `GDBus.Error:net.reactivated.Fprint.Error.AlreadyInUse`），界面点击「扫描新指纹」无响应。请**先关闭 GNOME 设置窗口**，再在终端直接录入：

```bash
fprintd-enroll                     # 默认录入右手食指，按提示多次轻触传感器
fprintd-verify                     # 验证识别
fprintd-enroll -f left-index-finger # 如需继续录入其他手指
```

## 5. 回滚方式

```bash
sudo rm -f /usr/local/lib/libfprint-2.so.2 /usr/local/lib/libfprint-2.so.2.0.0
sudo rm -f /etc/udev/rules.d/60-libfprint-2541-fe00.rules
sudo ldconfig
sudo udevadm control --reload-rules
sudo systemctl restart fprintd
sudo pam-auth-update --disable fprintd
```
