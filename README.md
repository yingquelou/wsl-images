# WSL 用 Docker rootfs

按发行版提供 WSL 用的 Docker rootfs（systemd / OpenRC + Docker），导入即可在 WSL 里跑
`docker`；当前覆盖 Ubuntu 与 Alpine。另有对应的 WSL 基础镜像（只带 `wsl.conf` 与发行版
图标，供本仓库和下游当底座）。

## 镜像

| 包 | 内容 | 标签 | 底座 |
| --- | --- | --- | --- |
| `ghcr.io/yingquelou/wsl-dockerd-rootfs` | 装好 Docker 守护进程的完整 rootfs | 发行版名（`alpine` / `ubuntu`） | 本仓库的 `wsl:<distro>` |
| `ghcr.io/yingquelou/wsl` | WSL 发行版基础镜像（`wsl.conf` + 图标，无 Docker） | 发行版名 | 上游 `base-images` 的对应发行版 |

`wsl:<distro>` 是从上游基础镜像派生的：底座镜像、套件、架构都由上游清单
`base-images.json` 决定，本仓库不写死 `alpine:latest`。

## 导入 WSL

先拿到 rootfs 包（`./scripts/export-rootfs.sh` 一键构建 + 导出，或直接 `docker export`），
然后在管理员 PowerShell 中：

```powershell
# Ubuntu 版
mkdir C:\WSL\Ubuntu-Docker
wsl --import Ubuntu-Docker C:\WSL\Ubuntu-Docker C:\path\to\rootfs-ubuntu.tar.gz --version 2

# Alpine 版
mkdir C:\WSL\Alpine-Docker
wsl --import Alpine-Docker C:\WSL\Alpine-Docker C:\path\to\rootfs-alpine.tar.gz --version 2
```

Windows 侧 `.wslconfig` 建议启用镜像网络：

```ini
[wsl2]
networkingMode=mirrored
```

## 启动与验证

### Ubuntu 版

```bash
wsl -d Ubuntu-Docker
# 内部：
ps -p 1 -o comm=          # systemd
systemctl status docker
docker version
```

### Alpine 版

```bash
wsl -d Alpine-Docker
# 内部：
ps -p 1 -o comm=          # init（WSL 的 init）
rc-service docker status
docker version
```

Alpine 版没有 systemd，PID 1 是 WSL 的 `/init`，OpenRC 由 `wsl.conf` 的 `boot.command`
拉起，Docker 服务由 OpenRC 管理。

## 两版差异

| 维度 | Ubuntu 版 | Alpine 版 |
| --- | --- | --- |
| 基础镜像 | `ubuntu:24.04` | `alpine:3.20` |
| init 系统 | systemd | OpenRC |
| 服务管理 | `systemctl` | `rc-service` / `rc-update` |
| 包管理 | apt | apk |
| Docker 来源 | Docker 官方 CE 源 | Alpine community 仓库 |
| rootfs 体积 | ~300MB+ | ~100MB 左右 |
| 默认 shell | bash | bash（已装） |
| WSL 启动命令 | `systemd=true` | `boot.command = /sbin/openrc default` |

## 注意事项

- **Alpine 的 docker 版本**由 Alpine 仓库决定，通常比 Docker 官方最新版略旧。一定要追新可以
  再加 Alpine 的 Docker CE 源（`https://download.docker.com/linux/alpine/v3.20`），community
  仓库一般够用。
- **OpenRC 在 WSL 中的行为**：`boot.command` 只在 WSL 启动时执行一次，`openrc default` 跑完
  即退出，服务作为后台进程继续运行。这是 WSL + Alpine 的常见做法。
- **镜像加速地址**：默认的 `docker.1panel.live`、`hub.rat.dev` 可能随时失效，建议换成自己可用的
  地址或公司内网 registry mirror。
- **两份 rootfs 互不干扰**，可同时导入并各自跑 Docker 守护进程；同时运行要把其中一个的
  `DOCKER_TCP_PORT` 改成 2376。
- **代理只在构建阶段生效**，导入后的 WSL 环境干净，不会继承 `HTTP_PROXY`。

## WSL2 mirrored 模式下 Docker 端口访问

**问题**：`networkingMode=mirrored` 下 Windows `localhost` 流量经 `loopback0` 投递到 WSL。
Docker 默认用 iptables DNAT 转发发布端口，但经 `loopback0` 进来的 `127.0.0.0/8` 包 DNAT 后
回程路由异常，Windows 侧连接超时。

**内置修复**（rootfs 已带，无需手动操作）：

1. `daemon.json` 启用 `userland-proxy: true`，让 `docker-proxy` 接管连接
2. `/usr/local/sbin/wsl-docker-host-access.sh` 在 iptables nat PREROUTING 顶部插入 RETURN 规则，
   跳过 Docker DNAT
3. 开机自启服务持续维护规则：Alpine 用 OpenRC，Ubuntu 用 systemd `wsl-docker-host-access.service`
4. `net.ipv4.ip_forward=1` 通过 sysctl 持久化
5. Ubuntu 的 `docker.service` drop-in 去掉默认的 `-H fd://`，避免与 `daemon.json` 的 `hosts` 冲突

**IPv6 `::1` 限制（无法在 rootfs 层修复）**：Windows `localhost` 优先解析为 `::1`，而 WSL2
mirrored 模式把 `::1` 包经 `loopback0` 投递后，Linux 内核 `ipv6_rcv()` 对非环回接口上的 `::1`
在 netfilter 之前就硬编码丢弃，sysctl / iptables 都绕不过。影响：

- `127.0.0.1:port`：正常（WSL2 设了 `route_localnet=1`）
- `localhost:port`（浏览器 / curl）：可用，Happy Eyeballs 会回退，延迟约 0.2s
- `localhost:port`（无 Happy Eyeballs 的客户端，如 .NET `Invoke-WebRequest`）：超时

## 自定义构建

`compose.yaml` 一份配置构建各个发行版的 rootfs（当前 Ubuntu / Alpine 两个 service），
所有可变项都在 `build.args` 里（YAML 锚点
`x-common-args` 让两份共享通用参数）：`TZ`、`USERNAME` / `USER_UID` / `USER_GID` /
`USER_PASSWORD` / `ROOT_PASSWORD`、`WSL_DEFAULT_USER`、`WSL_AUTOMOUNT_ENABLED` /
`WSL_INTEROP_ENABLED`、`DOCKER_TCP_HOST` / `DOCKER_TCP_PORT`、`DOCKER_REGISTRY_MIRRORS`、
`DOCKER_LOG_MAX_SIZE` / `DOCKER_LOG_MAX_FILE`、`LANG_CODE` / `EXTRA_LANG`，以及各发行版的
软件源（`UBUNTU_MIRROR`、`ALPINE_MIRROR`、`DOCKER_CE_MIRROR`）。

```bash
./scripts/export-rootfs.sh [输出目录]     # 构建 + 创建容器 + 导出 tar.gz + 清理，默认 ./dist
```

Dockerfile 内部只用 `ARG`，不硬编码源或路径；构建逻辑与参数细节见
[`Dockerfile.ubuntu`](https://github.com/yingquelou/wsl-images/blob/master/Dockerfile.ubuntu)、
[`Dockerfile.alpine`](https://github.com/yingquelou/wsl-images/blob/master/Dockerfile.alpine)
的注释。

## 维护者

本仓库有两层产物，都从上游 `base-images` 取底座：

- **L1 `wsl:<distro>`**：`wsl-base/Dockerfile.<distro>` + `.github/workflows/wsl-base.yml`，
  平台与底座由 `scripts/wsl-plan.py` 从 `base-images.json` 解析。
  ```bash
  python3 scripts/wsl-plan.py --manifest base-images.json     # 看会构建什么
  gh workflow run wsl-base.yml -f publish=true                # 发布全部已接管的发行版
  gh workflow run wsl-base.yml -f distro=alpine -f arch=linux/amd64 -f publish=true
  ```
  `publish=false` 只构建不推送，用来验证 Dockerfile 与底座；`base_image` 是排查用的强制覆盖。
- **L0 带 dockerd 的 rootfs**：`Dockerfile.<distro>` + `compose.yaml`，本地构建导出。

包版本列表的卫生由 `gc.yml` 负责：从真实标签出发做可达性分析，删掉无标签、无引用的版本
（判定逻辑用上游 `base-images/scripts/registry-gc.py` 的唯一实现）。每周一自动演练，
要真删在 Actions 里勾 `apply`（需要 `GHCR_TOKEN`，工作流令牌没有 `delete:packages`）。

新增一个发行版时（`Dockerfile.<distro>` 落地），topics 不用手改：发行版名由上游脚本
从根目录的 `Dockerfile.*` 自动派生，跑一次对账即可：

```bash
python3 ../base-images/scripts/repo-topics.py --decl .github/topics.json
python3 ../base-images/scripts/repo-topics.py --decl .github/topics.json --apply
```

`.github/topics.json` 只声明固定项（`wsl` / `dockerd` / `systemd` 等）。别直接
`gh api -X PUT .../topics`：那是整体覆盖语义，漏抄一项就丢 topic。三个仓库的定期对账在
上游 `base-images/.github/workflows/topics.yml`，每周一盘一次，有差异只打 warning。
