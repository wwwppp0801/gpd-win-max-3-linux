# 内置麦克风（ALC245）修复与 PipeWire 降噪

## 问题现象

1. 默认选中的数字麦克风（`acp-pdm-mach` / `Digital Microphone`）采样为恒定满幅直流偏置，录音完全无声。
2. 真正可用的模拟立体声麦克风（`ALC245 Analog` / `Stereo Microphone`）被 ALSA UCM 误标为 `avail: no`（误绑定外接 Mic Jack），导致 GNOME 声音设置将其隐藏且无法设为默认。
3. 启用模拟麦克风后，若输入音量拉满（`Internal Mic Boost +30 dB` 与 `Capture +30 dB` 叠加），底噪极大。

## 解决方案

### 1. 对 ALC245 禁用 UCM（让内置模拟麦克风可见）

创建 `~/.config/wireplumber/wireplumber.conf.d/51-gpd-alc245-no-ucm.conf`（如 PCI 地址不同，可通过 `wpctl status` / `pactl list cards` 确认声卡名）：

```conf
monitor.alsa.rules = [
  {
    matches = [
      {
        device.name = "alsa_card.pci-0000_64_00.6"
      }
    ]
    actions = {
      update-props = {
        api.alsa.use-ucm = false
      }
    }
  }
]
```

### 2. 启用 PipeWire 内置 WebRTC 降噪虚拟源

创建 `~/.config/pipewire/pipewire.conf.d/60-echo-cancel.conf`：

```conf
context.modules = [
  {
    name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      aec.args = {
        webrtc.gain_control = true
        webrtc.noise_suppression = true
        webrtc.high_pass_filter = true
        webrtc.extended_filter = true
      }
      source.props = {
        node.name = "echo-cancel-source"
        node.description = "内置麦克风（降噪）"
        priority.session = 3000
      }
    }
  }
]
```

### 3. 重启音频服务并调整硬件增益

```bash
systemctl --user restart pipewire pipewire-pulse wireplumber
```

然后将物理模拟麦克风的输入音量调至约 **30%**（避免 `+30 dB` Mic Boost 放大底噪），系统默认输入会自动切换为 `内置麦克风（降噪）`。

## 回滚方式

删除上述两个 `.conf` 文件并执行 `systemctl --user restart pipewire pipewire-pulse wireplumber`。
