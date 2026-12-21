# oled-saver

面向 OLED 屏幕的 GNOME Wayland 屏保：**纯黑背景（OLED 像素关闭）+ 少量持续漂移的渐隐彗星/彩条 + 漫游文字**，总发光面积约 5%，没有其它固定元素，适合 AMOLED 屏（如 GPD Win Max 3 的 165 Hz AMOLED）。

## 特性

- **GPU 渲染**：实时动画走 GTK4 GSK 场景图（只用纹理/文字节点），由 widget tick callback 跟随 compositor frame clock；`fps=0`（默认）每个刷新周期都重绘（165 Hz 屏即 165 FPS），显式设置 1–240 时低于刷新率会按整数分频保持均匀帧间距。
- **省电**：进入常驻状态超过 `dim_after_seconds`（默认 90 秒，0 可关闭）后在约 5 秒内平滑调暗至 `dim_brightness`（默认 0.40）；可选 `idle_fps > 0` 同时降帧（默认 0 保持原帧率）。
- **随机形态**：每次启动随机生成曲线/彩条形态，运行中缓慢起伏、色相流转；用 `--seed N` 可复现。
- **空闲检测**：通过 D-Bus `org.gnome.Mutter.IdleMonitor` 监听空闲（默认 120 秒），任意键盘/鼠标/触摸输入即淡出退出。
- **防冲突**：弹出前检查 `org.gnome.SessionManager.IsInhibited(8)`，视频播放器等已抑制空闲时跳过本轮。
- **通知抑制**：显示期间临时打开 GNOME 勿扰（`org.gnome.desktop.notifications show-banners=false`），退出恢复原值。
- **两种风格**：`bezier`（渐变彗星，默认）/ `bars`（胶囊彩条）。

## 安装与依赖

需要发行版自带的 Python 3 + GTK4 + PyGObject + Cairo（无第三方 pip 依赖）：

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 python3-cairo
```

用户级安装（不需要 sudo），会装到 `~/.local/bin/oled-saver`、`~/.local/share/oled-saver` 并创建 `~/.config/autostart/oled-saver.desktop`：

```bash
./install.sh                   # 幂等；已有配置保留
./install.sh --reset-config    # 用仓库 config.json 覆盖用户配置
./install.sh --uninstall       # 卸载（保留 ~/.config/oled-saver/config.json）
./install.sh --dry-run         # 只打印动作
```

开发模式直接运行：`./run.sh`。

## 用法

```bash
oled-saver --preview             # 立即全屏预览（任意输入退出）
oled-saver --preview --seed 42   # 固定曲线形态预览
oled-saver --smoke               # 冒烟模式：展示约 1.5 秒后自动淡出（适合 broadway 测试）
oled-saver --dump-frame /tmp/frame.png --time 10   # 离屏渲染单帧 PNG（不依赖显示器）
oled-saver --config ~/my.json --idle 60
```

登录 GNOME 后由 autostart 拉起，是用户会话进程（不是系统服务）；崩溃不会自动重启。

## 配置

`~/.config/oled-saver/config.json`（缺失时使用内置默认值）。常用字段：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `idle_seconds` | 120 | 空闲多久触发（秒） |
| `style` | `bezier` | `bezier` / `bars` |
| `curves` / `bars` | 7 / 7 | 几何体数量（上限 12） |
| `fps` | 0 | 0=跟随刷新率；1–240 为上限 |
| `idle_fps` | 0 | 调暗后帧率；0 保持原帧率，5–240 可降帧 |
| `dim_after_seconds` | 90 | 常驻后多久开始调暗；0 关闭 |
| `dim_brightness` | 0.40 | 调暗目标亮度（0.05–1.0） |
| `brightness` | 0.85 | 整体亮度 |
| `speed` | 2.2 | 动画速度倍率 |
| `fade_in_seconds` / `fade_out_seconds` | 1.2 / 0.35 | 淡入淡出时长 |
| `motion_threshold` | 12.0 | 鼠标移动触发退出的像素阈值 |
| `text` / `text_size` / `text_alpha` | `GENSPARK` / 0.08 / 0.70 | 漫游文字及大小/透明度 |
| `suppress_notifications` | true | 显示期间开勿扰 |
| `seed` | 0 | 0=随机；非 0 固定形态 |

## 已知限制与踩过的坑

- 本工具是普通 Wayland 全屏窗口，不是 GNOME 锁屏层，无法覆盖 Shell 自己绘制的 UI；被 compositor 提升的其它窗口（尤其 XWayland/Electron 弹窗）仍可能盖在屏保上方，彻底解决需要 GNOME Shell 扩展。
- 动画展示期间会持有 GNOME idle inhibit（`Inhibit(..., 8)`），从而抑制系统在屏保之上继续熄屏或自动锁屏；退出动画时立即释放。
- GTK 4.22 默认的 Vulkan 后端在本机 165 Hz 全屏下会因 swapchain 失配卡死主循环，因此应用内默认强制 `GSK_RENDERER=gl`（可用环境变量覆盖）。
- GTK 4.22 的 GL/Vulkan 渲染器会泄漏每帧新建的 `GskPath` 节点，因此实时场景不使用填充/描边路径，只用纹理与文字节点。
- 无硬件加速的后端（如 `GDK_BACKEND=broadway`）下 GSK 会回退软件渲染。

## 测试

```bash
python3 -m unittest discover -s tests -v
# 或：python3 -m pytest tests/ -q
```

## 许可

MIT License，见仓库根目录 [`LICENSE`](../LICENSE)。
