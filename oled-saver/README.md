# oled-saver

面向 OLED 屏幕的 GNOME Wayland 屏保：**纯黑背景（OLED 像素关闭）+ 少量拖着星尘的渐隐彗星/彩条 + 漫游文字**，低发光占比（单测约束 <12%），没有固定元素，适合 AMOLED 屏（如 GPD Win Max 3 的 165 Hz AMOLED）。

## 特性

- **着色器渲染**：几何与着色全部由 OpenGL ES 3.0 着色器完成（`Gtk.GLArea` + ctypes 直调 Mesa，无 PyOpenGL 依赖），Python 每帧只更新几十个 uniform、发出 3 次 draw call。
- **按需唤醒**：`fps=0`（默认）取不超过 90 的最大整数分频（165 Hz 屏为 82.5 FPS，60 Hz 屏为 60 FPS），唤醒时刻锁定 vblank 相位，其余刷新周期进程休眠。
- **守护进程与展示进程分离**：常驻进程只用 Gio，不加载 GTK/OpenGL；每次空闲触发拉起一个展示子进程，退出后图形栈内存全部归还系统。
- **省电**：常驻超过 `dim_after_seconds`（默认 90 秒，0 可关闭）后在约 5 秒内平滑调暗至 `dim_brightness`（默认 0.40）；可选 `idle_fps > 0` 同时降帧。
- **防烧屏**：彗星每飞完一程就换航道、方向和颜色，航道长期均匀覆盖全屏；彩条整体缓慢上下游走；文字大范围漫游并呼吸；低于约半个灰阶的光晕直接输出纯黑。
- **随机形态**：每次展示随机生成；用 `--seed N` 可复现。
- **空闲检测**：通过 D-Bus `org.gnome.Mutter.IdleMonitor` 查询空闲（默认 120 秒），未到阈值时直接睡到最早可能触发的时刻，不做每秒轮询，任意键盘/鼠标/触摸输入即淡出退出。
- **防冲突**：弹出前检查 `org.gnome.SessionManager.IsInhibited(8)`，视频播放器等已抑制空闲时跳过本轮。
- **通知抑制**：显示期间临时打开 GNOME 勿扰（`org.gnome.desktop.notifications show-banners=false`），退出恢复原值。
- **两种风格**：`bezier`（渐变彗星，默认）/ `bars`（胶囊彩条）。

## 安装与依赖

需要发行版自带的 Python 3 + GTK4 + PyGObject + Cairo 与支持 OpenGL ES 3.0 的 Mesa（`libgles2` 是 GTK4 的依赖，无第三方 pip 依赖）：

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
oled-saver --smoke               # 冒烟模式：展示约 1.5 秒后自动淡出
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
| `fps` | 0 | 0=自动（刷新率整数分频，不超过 90）；1–240 为上限，设 240 即满刷新率 |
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
- GTK 4.22 的 GL/Vulkan 渲染器会泄漏每帧新建的 `GskPath` 节点；`Gtk.GraphicsOffload` 包裹 `GLArea` 时每帧也泄漏约 400 字节（与渲染内容、GSK 后端无关），所以这里直接使用裸 `GLArea`。
- 旧版在常驻进程里反复创建窗口，已关闭的窗口从不析构（推测是信号回调闭包与窗口互相引用，未逐一定位）：实测弹出 41 次匿名内存 45→92 MB、线程 18→27。单次展示内存是平的，只看长时间预览发现不了，要用 `tools/bench.py --cycles` 测。
- GTK 帧时钟空闲后再被唤醒会立即绘制、不等 vblank，用固定延时降帧会与刷新拍频（目标 82.5 实测 138 FPS 且长短帧交替），所以唤醒必须锁定到呈现时间的相位。
- 没有 OpenGL ES 3.0 的环境（如部分 broadway 后端）会报错并返回非零。

## 性能

GPD Win Max 3（Radeon 8060S），`tools/bench.py` 在隔离的 headless gnome-shell（2400x1504@165）中测得，CPU 为单核口径：

| | 旧版（GSK 节点，每帧） | 新版默认（82.5 FPS） | 新版 `fps=60`（55 FPS） |
| --- | --- | --- | --- |
| 屏保进程 CPU | 89.20% | 5.13% | 3.95% |
| 屏保进程 GPU GFX / Compute | 12.90% / 0.57% | 1.59% / 0 | 1.08% / 0 |
| gnome-shell CPU / GFX | 4.57% / 1.11% | 3.30% / 0.95% | 2.80% / 0.63% |
| 反复弹出约 40 次后的常驻内存（匿名） | 45→92 MB，持续增长 | 15.1→15.2 MB | 同左 |

## 测试

```bash
python3 -m unittest discover -s tests -v
# 或：python3 -m pytest tests/ -q

# 资源占用 / 泄漏基准：默认在隔离的 headless gnome-shell 里跑，不影响当前桌面
python3 tools/bench.py --seconds 300 --interval 30     # 单次展示：CPU、GPU、内存曲线、帧间隔
python3 tools/bench.py --cycles 40                     # 守护进程反复弹出/鼠标唤醒退出
python3 tools/bench.py --current-session --seconds 60  # 在当前桌面实测（会全屏）
```

## 许可

MIT License，见仓库根目录 [`LICENSE`](../LICENSE)。
