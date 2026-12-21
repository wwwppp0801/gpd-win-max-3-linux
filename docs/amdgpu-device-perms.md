# amdgpu 驱动重置后 GPU 设备节点权限丢失

## 现象

在跑 ROCm / PyTorch / llama.cpp 等负载时触发一次 `amdgpu` 驱动 fini/reset 后，`/dev/kfd`、`/dev/dri/renderD128` 被内核重建为 `root:render`，普通用户不在 `render`/`video` 组时新进程 `open()` 直接 `EACCES`，表现为：

- `torch.cuda.device_count()` 看到 0 个 GPU；
- ROCm 初始化报无法打开 `/dev/kfd`；
- 已启动的进程可能仍正常，只有新进程失败，容易误判成驱动或 Python 环境问题。

## 修复

`scripts/fix-gpu-perms.sh` 会：

1. 把当前用户（`SUDO_USER`，无则 `$USER`）加入 `render`、`video` 组；
2. 给现有 `/dev/kfd`、`/dev/dri/renderD*`、`/dev/dri/card*` 补 ACL，立即生效；
3. 写入 `/etc/udev/rules.d/99-gpu-perms.rules`，以后节点重建时给当前登录会话用户自动加 `uaccess` ACL（由 systemd-logind 授予）：

```udev
KERNEL=="kfd", TAG+="uaccess"
KERNEL=="renderD*", TAG+="uaccess"
KERNEL=="card*", TAG+="uaccess"
```

4. 重载 udev 并触发 DRM 子系统。

```bash
bash scripts/fix-gpu-perms.sh
```

脚本内部会自行 `sudo`（需要输入一次管理员口令）。执行完最后会打印当前用户对各节点的 `R_OK | W_OK` 检查结果，应全为 `True`。

## 备注

- 组变更对已登录会话不立即生效，靠步骤 2/3 的 ACL 保证当前会话马上可用；重新登录后组权限也会生效。
- 该规则只授予当前活动本地会话用户 `uaccess` ACL，不使用 `MODE=0666`，也不把用户加入 `input` 等无关组。
