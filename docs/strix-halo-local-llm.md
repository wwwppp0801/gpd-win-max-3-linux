# Strix Halo（Ryzen AI MAX+ 395 / Radeon 8060S）本地大模型与生图实测笔记

测试环境：GPD Win Max 3，128 GiB 统一内存，Ubuntu 26.04 / 内核 7.0，ROCm gfx1151（Radeon 8060S），无免密 sudo。以下路径均为示例，按本机实际目录调整。

> 前置：先按 [`gpu-gtt-memory.md`](gpu-gtt-memory.md) 把 BIOS `UMA Frame Buffer Size` 调到最小并把 `ttm.pages_limit` 放大，否则大模型装不进 GTT。GiB 级权重靠的是 GTT（可借用系统内存），不是 BIOS 划出的 VRAM。

## 1. 内存 / GTT 速记

- 128 GiB 物理内存，BIOS carveout 设到最小（512 MiB）后：VRAM 0.5 GiB + GTT 约 100 GiB（`ttm.pages_limit=26214400`），`free -h` 可见总内存约 122 GiB。
- 同时给桌面留出内存时，`ttm.pages_limit` 建议不超过 112 GiB 档；`ttm.pages_limit` 是上限而非预留，设高不会立刻占满，但权重实际用到那么多时系统要留够余量。
- `/dev/kfd` 与 `/dev/dri/renderD128` 对普通用户的权限问题见 [`amdgpu-device-perms.md`](amdgpu-device-perms.md)。

## 2. llama.cpp（Vulkan）

- 用官方 `llama-bXXXX-bin-ubuntu-vulkan-x64` 二进制即可，免编译、免 ROCm。
- 典型参数：

```bash
llama-server -m <Q4/Q8 量化模型.gguf> --mmproj <mmproj-F16.gguf> \
  -ngl 99 --flash-attn on -c 32768 \
  --cache-type-k q8_0 --cache-type-v q8_0 --jinja \
  --host 127.0.0.1 --port 8080
```

- 实测（Qwen3.8-27B UD-Q4_K_XL 17.66 GB + mmproj）：加载约 3.3 s，decode 约 11.9 tok/s，prefill 约 38 tok/s，VRAM/GTT 占用约 22 GB。
- 实测（带草稿模型投机解码）：decode 约 16 tok/s，草稿接受率约 74%。
- 坑：
  - Vulkan 后端下部分模型不支持 K/V Flash Attention，脚本应自动回退关闭。
  - llama.cpp 新版把投机解码参数改名：`--draft-max/min` → `--spec-draft-n-max/n-min`，`--draft-p-min` → `--spec-draft-p-min`，旧名会直接报 `argument has been removed`。

## 3. Strata（hip-halo 引擎）

- 原生 `gfx1151` 的 HIP 引擎，适合 IQ2_XS 之类超低比特量化的大 MoE 模型（68 GB 级权重能在 100 GiB GTT 下跑 128K 上下文）。
- 实测（Qwen3.8-Flash-Next IQ2_XS，131072 上下文，int8 KV）：prefill 约 48.7 tok/s，decode 约 22.1 tok/s；VRAM 约 3 GiB，GTT 约 43 GiB，常驻专家约 10 GiB。
- 坑：
  - 启动器会从 GitHub release 重下约 270 MB 引擎，代理慢时可能卡在旧锁；离线装法：
    `strata.py components install-file <strata-engine-hip-halo.tar.gz> --wait 60`
    若残留锁，删 `~/.local/share/strata/components/.updates/update.lock` 及 `partial/`。
  - 不接受 `--listen 127.0.0.1`，用 `--access local`；`--no-api-key` 仅在 `--access local` 下安全。
  - `setup.py` 直接运行会尝试重新编译引擎并失败，需要显式传 `--prepare-pack`。

## 4. ComfyUI（ROCm）

- 安装 torch 使用官方 gfx1151 nightly 源：

```bash
pip install --index-url https://rocm.nightlies.amd.com/v2/gfx1151/ torch torchvision torchaudio
```

  装其它包时需 `--index-strategy unsafe-best-match`，否则 `+rocm` 本地版本号解析不出来。
- 设备在 ComfyUI 中显示为 `cuda:0 Radeon 8060S Graphics`（ROCm 伪装成 CUDA 接口）。
- 模型统一放独立数据盘，用 `extra_model_paths.yaml` 挂载：

```yaml
base_path: /data/comfy-models/
is_default: true
```

- 单次生图内存预算（DiT + 文本编码器 + VAE 合计 ≤30 GiB 比较稳，量化权重驻留显存池按文件大小算）：

| 栈 | DiT | 文本编码器 | VAE | 合计 |
| --- | --- | --- | --- | --- |
| Anima / WAI-ANIMA（2B 动漫基座） | 3.9 GiB | 1.1 GiB（Qwen3 0.6B） | 0.24 GiB | ~5.3 GiB |
| SDXL + IPAdapter×2 + ViT-H | 6.5 GiB（含 TE/VAE） | — | — | ~10.6 GiB |
| Qwen-Image 系 int8 | 7–14 GiB | 8.9 GiB | 0.65 GiB | ~17–24 GiB |

- TE/VAE 配对要按 `comfy/sd.py` 与 `comfy/text_encoders/*` 的 `type` 选，错配会出绿紫噪点或纯色：
  - Anima / WAI-ANIMA = `qwen_3_06b_base`（type `stable_diffusion`）+ `qwen_image_vae`
  - FLUX.2 / FLUX.3 Klein = `qwen3vl_4b`（type `flux3`）+ `flux2-vae`
  - Qwen-Image 2.1 = `qwen3.5_9b_*_pe_*`（type `qwen_image`）+ `qwen_image_2.1_vae_bf16`，UNet 后接对应 cache 节点
  - Z-Image Turbo = `qwen_3_4b`（type `lumina2`）+ `ae`
- IPAdapter 人设参考链路：`CheckpointLoaderSimple → IPAdapterUnifiedLoader(PLUS / PLUS FACE) → IPAdapter×N（多人设链式叠加，weight 0.55–0.8）→ KSampler`；参考图放 `ComfyUI/input/` 下子目录。
- 坑：
  - 部分 HF 模型仓库是 gated（直连 401），换结构一致的社区镜像。
  - `comfyui-workflow-templates` 的 media 子包全是小文件且极慢，装的时候 `--no-deps` 跳过并单独补 `comfyui-workflow-templates-core`。
  - 用 `python main.py --listen 0.0.0.0 --port 8188 --gpu-only` 启动，大模型场景下 `--gpu-only` 可减少 CPU 侧内存抖动。

## 5. 模型下载渠道实测（国内网络）

| 渠道 | 直连速度 | 说明 |
| --- | --- | --- |
| ModelScope.cn | 22–43 MB/s | 首选，直连；100 MB 分段实测可达 43 MB/s |
| hf-mirror.com | ~1.9 MB/s | 直连，波动大 |
| huggingface.co | 0 B/s 直连 | 需代理，代理后约 1–2.7 MB/s |
| rocm.nightlies.amd.com | 快 | 直连，装 torch 用 |

对国内镜像与 AMD 源要先清掉代理变量，否则会绕道代理变慢：

```bash
env -u http_proxy -u https_proxy -u all_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY <command>
```

## 6. 本地推理服务化与切换

- 已量化的大 MoE / 35B 级模型（例如 Qwen4-35B-A3B 系）在 Strix Halo 上，不同运行时（Halogen 容器、Loom、Gufo、llama.cpp、Ciru 等）各有擅长的场景：
  - 统一对外用同一个端口与同一个模型 ID（如 `http://127.0.0.1:8731/v1`、`qwen4-35b-a3b`），客户端（OpenCode / SillyTavern 等）只配一个 provider；
  - 改引擎只在本地启动器里单活切换，避免多个运行时抢同一份显存/内存；
  - 实测 12.8K 长文、temp 0 下，优化过的 Strix Halo 运行时短代码可达 160+ tok/s、prose 约 90 tok/s，冷 prefill 约 2,500 tok/s（数字随版本与量化变化，自行复测）。
- 这类超大权重（60–100 GB 级）必须放在 NVMe 数据盘，别塞系统盘；下载用 aria2c 多连接 + 断点续传。
