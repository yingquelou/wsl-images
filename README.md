# wsl-dockerd-rootfs

本仓库负责 **WSL 场景下的镜像**，分三层，别混在一起：

| 层 | 产物 | 位置 | 谁维护 |
| --- | --- | --- | --- |
| L1 WSL 发行版基础镜像 | `ghcr.io/yingquelou/wsl:<distro>` | `wsl-base/Dockerfile.<distro>` + `.github/workflows/wsl-base.yml` | 本仓库 |
| L2 带 dockerd 的 rootfs | `ghcr.io/yingquelou/wsl-dockerd-rootfs:<distro>` | `Dockerfile.<distro>`（`FROM .../wsl:<distro>`） | 本仓库 |
| L3 纯 OCI 分发基础镜像 | `ghcr.io/yingquelou/alpine:<suite>` 等 | [docker-images](https://github.com/yingquelou/docker-images) | 上游仓库 |

L1 原先由 docker-images 构建（`wsl:alpine`）。它带 `wsl.conf` / 发行版图标等 WSL 专有定制，
不属于「纯 Linux 分发基础镜像」的职责，因此移交到本仓库——WSL 的东西都在这一个仓库里，
上游只负责与 WSL 无关的 OCI 基础镜像。

本仓库是 docker-images 的**直接下游**：底座镜像不用手填，`scripts/wsl-plan.py` 从上游
`base-images.json` 里解析（发行版的套件、架构、架构名→OCI 平台串都由上游给），所以上游
换套件时这里不会悄悄落后一个版本，也不会给已经下线的底座打镜像。

```bash
# 看会构建什么（底座取自上游清单）
python3 scripts/wsl-plan.py --manifest base-images.json

# 发布：留空 distro 就是仓库里已接管的全部（wsl-base/Dockerfile.*）
gh workflow run wsl-base.yml -f publish=true
gh workflow run wsl-base.yml -f distro=alpine -f arch=linux/amd64 -f publish=true
```

`publish=false` 只构建不推送，用来验证 Dockerfile 与底座是否可用；`base_image` 输入是
排查用的强制覆盖，正常流程不要填。

首次发布需要 wsl 包给本仓库 Actions 写权限（包的 Manage Actions access 里加 Write）。

包版本列表的卫生由 `gc.yml` 负责：从真实标签出发做可达性分析，删掉无标签、无引用的
版本（判定逻辑用上游 `docker-images/scripts/registry-gc.py` 的唯一实现）。每周一自动
演练，要真删在 Actions 里勾 `apply`（需要 `GHCR_TOKEN`，工作流令牌没有 `delete:packages`）。

---

## 双系统 rootfs 方案

下面给出完整的双系统方案。目录结构如下：

```
wsl-docker-rootfs/
├── Dockerfile.ubuntu      # 沿用上一版，稍作整理
├── Dockerfile.alpine      # 新增，Alpine + OpenRC
├── compose.yaml           # 一份配置同时构建两份 rootfs
└── scripts/
    └── export-rootfs.sh   # 一键导出两份 tar
```

所有可变项都集中在 `compose.yaml` 的 `build.args`，Dockerfile 内部只用 `ARG`，不硬编码任何源或路径。

---

## 📄 Dockerfile.ubuntu

和上一版基本一致，仅将文件顶部注释里的构建命令去掉（改由 compose 统一构建），其余不变。

```dockerfile
# ============================================================
# Ubuntu 24.04 + systemd + Docker Engine
# 由 compose.yaml 统一构建，所有可配置项通过 build.args 传入
# ============================================================

FROM ubuntu:24.04

# ============================================================
# 可配置参数
# ============================================================

ARG TZ=Asia/Shanghai
ARG LANG_CODE=zh_CN.UTF-8
ARG EXTRA_LANG=en_US.UTF-8

ARG HTTP_PROXY=""
ARG HTTPS_PROXY=""
ARG NO_PROXY="localhost,127.0.0.1,::1"

ARG UBUNTU_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/ubuntu
ARG UBUNTU_SECURITY_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/ubuntu
ARG DOCKER_CE_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/docker-ce/linux/ubuntu

ARG USERNAME=dev
ARG USER_UID=1000
ARG USER_GID=1000
ARG USER_PASSWORD=dev
ARG ROOT_PASSWORD=wsl

ARG DOCKER_TCP_HOST=127.0.0.1
ARG DOCKER_TCP_PORT=2375
ARG DOCKER_REGISTRY_MIRRORS="https://docker.1panel.live,https://hub.rat.dev"
ARG DOCKER_LOG_MAX_SIZE=10m
ARG DOCKER_LOG_MAX_FILE=3

ARG WSL_DEFAULT_USER=dev
ARG WSL_AUTOMOUNT_ENABLED=true
ARG WSL_INTEROP_ENABLED=true

# ============================================================
# 构建逻辑
# ============================================================

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=${TZ} \
    LANG=${LANG_CODE} \
    HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY} \
    NO_PROXY=${NO_PROXY} \
    http_proxy=${HTTP_PROXY} \
    https_proxy=${HTTPS_PROXY} \
    no_proxy=${NO_PROXY}

# ---------- 替换 APT 源 ----------
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
        sed -i "s|http://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources; \
        sed -i "s|http://security.ubuntu.com/ubuntu|${UBUNTU_SECURITY_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources; \
        sed -i "s|https://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources; \
        sed -i "s|https://security.ubuntu.com/ubuntu|${UBUNTU_SECURITY_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources; \
    fi; \
    if [ -f /etc/apt/sources.list ]; then \
        sed -i "s|http://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g" /etc/apt/sources.list; \
        sed -i "s|http://security.ubuntu.com/ubuntu|${UBUNTU_SECURITY_MIRROR}|g" /etc/apt/sources.list; \
    fi

# ---------- 基础系统 ----------
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl gnupg lsb-release apt-transport-https \
        software-properties-common systemd systemd-sysv sudo \
        vim nano wget git net-tools iproute2 iputils-ping dnsutils \
        bash-completion locales tzdata \
    && ln -snf /usr/share/zoneinfo/${TZ} /etc/localtime \
    && echo ${TZ} > /etc/timezone \
    && locale-gen ${LANG_CODE} ${EXTRA_LANG} \
    && update-locale LANG=${LANG_CODE} \
    && rm -rf /var/lib/apt/lists/*

# ---------- Docker CE ----------
RUN install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL ${DOCKER_CE_MIRROR}/gpg \
       | gpg --dearmor -o /etc/apt/keyrings/docker.gpg \
    && chmod a+r /etc/apt/keyrings/docker.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
       ${DOCKER_CE_MIRROR} \
       $(lsb_release -cs) stable" \
       > /etc/apt/sources.list.d/docker.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        docker-ce docker-ce-cli containerd.io \
        docker-buildx-plugin docker-compose-plugin \
    && rm -rf /var/lib/apt/lists/*

# ---------- daemon.json ----------
RUN mkdir -p /etc/docker \
    && MIRRORS_JSON=$(echo "${DOCKER_REGISTRY_MIRRORS}" | awk -F',' '{ \
         printf "["; \
         for (i=1; i<=NF; i++) { \
           gsub(/^[ \t]+|[ \t]+$/, "", $i); \
           printf "\"%s\"", $i; \
           if (i<NF) printf ","; \
         } \
         printf "]"; \
       }') \
    && cat > /etc/docker/daemon.json <<EOF
{
  "hosts": [
    "unix:///var/run/docker.sock",
    "tcp://${DOCKER_TCP_HOST}:${DOCKER_TCP_PORT}"
  ],
  "tls": false,
  "registry-mirrors": ${MIRRORS_JSON},
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "${DOCKER_LOG_MAX_SIZE}",
    "max-file": "${DOCKER_LOG_MAX_FILE}"
  }
}
EOF

# ---------- wsl.conf ----------
RUN cat > /etc/wsl.conf <<EOF
[boot]
systemd=true

[user]
default=${WSL_DEFAULT_USER}

[automount]
enabled=${WSL_AUTOMOUNT_ENABLED}
mountFsTab=true
root=/mnt/
options=metadata,uid=${USER_UID},gid=${USER_GID},umask=0022,fmask=111,case=off

[network]
generateResolvConf=true

[interop]
enabled=${WSL_INTEROP_ENABLED}
appendWindowsPath=true
EOF

# ---------- 默认用户 ----------
RUN groupadd --gid ${USER_GID} ${USERNAME} \
    && useradd --uid ${USER_UID} --gid ${USER_GID} -m -s /bin/bash ${USERNAME} \
    && echo "${USERNAME}:${USER_PASSWORD}" | chpasswd \
    && echo "${USERNAME} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/${USERNAME} \
    && chmod 0440 /etc/sudoers.d/${USERNAME} \
    && usermod -aG docker ${USERNAME}

RUN echo "root:${ROOT_PASSWORD}" | chpasswd \
    && chsh -s /bin/bash root

RUN systemctl enable docker.service containerd.service

# ---------- 清空代理，避免污染 ----------
ENV HTTP_PROXY= HTTPS_PROXY= NO_PROXY= \
    http_proxy= https_proxy= no_proxy=

CMD ["/bin/bash"]
```

---

## 📄 Dockerfile.alpine

Alpine 用 OpenRC 替代 systemd，其余思路与 Ubuntu 版一致。

```dockerfile
# ============================================================
# Alpine + OpenRC + Docker Engine
# 轻量，导入 WSL 后约 100MB 左右
# ============================================================

FROM alpine:3.20

# ============================================================
# 可配置参数
# ============================================================

ARG TZ=Asia/Shanghai
ARG ALPINE_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/alpine
ARG ALPINE_VERSION=v3.20

ARG HTTP_PROXY=""
ARG HTTPS_PROXY=""
ARG NO_PROXY="localhost,127.0.0.1,::1"

ARG USERNAME=dev
ARG USER_UID=1000
ARG USER_GID=1000
ARG USER_PASSWORD=dev
ARG ROOT_PASSWORD=wsl

ARG DOCKER_TCP_HOST=127.0.0.1
ARG DOCKER_TCP_PORT=2375
ARG DOCKER_REGISTRY_MIRRORS="https://docker.1panel.live,https://hub.rat.dev"
ARG DOCKER_LOG_MAX_SIZE=10m
ARG DOCKER_LOG_MAX_FILE=3

ARG WSL_DEFAULT_USER=dev
ARG WSL_AUTOMOUNT_ENABLED=true
ARG WSL_INTEROP_ENABLED=true

# ============================================================
# 构建逻辑
# ============================================================

ENV TZ=${TZ} \
    HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY} \
    NO_PROXY=${NO_PROXY} \
    http_proxy=${HTTP_PROXY} \
    https_proxy=${HTTPS_PROXY} \
    no_proxy=${NO_PROXY}

# ---------- 替换 APK 源（直接重写，避免解析原文件） ----------
RUN printf '%s/%s/main\n%s/%s/community\n' \
        "${ALPINE_MIRROR}" "${ALPINE_VERSION}" \
        "${ALPINE_MIRROR}" "${ALPINE_VERSION}" \
        > /etc/apk/repositories \
    && cat /etc/apk/repositories

# ---------- 基础系统 ----------
RUN apk update && apk add --no-cache \
        bash bash-completion \
        curl ca-certificates openssl \
        gnupg \
        sudo \
        tzdata \
        vim nano wget git \
        net-tools iproute2 bind-tools \
        procps \
        util-linux \
        openrc \
        rsyslog \
    && cp /usr/share/zoneinfo/${TZ} /etc/localtime \
    && echo ${TZ} > /etc/timezone

# ---------- Docker Engine + CLI + Compose ----------
RUN apk add --no-cache \
        docker \
        docker-cli \
        docker-cli-buildx \
        docker-cli-compose \
        containerd \
        runc \
        iptables \
        ip6tables

# ---------- daemon.json ----------
RUN mkdir -p /etc/docker \
    && MIRRORS_JSON=$(echo "${DOCKER_REGISTRY_MIRRORS}" | awk -F',' '{ \
         printf "["; \
         for (i=1; i<=NF; i++) { \
           gsub(/^[ \t]+|[ \t]+$/, "", $i); \
           printf "\"%s\"", $i; \
           if (i<NF) printf ","; \
         } \
         printf "]"; \
       }') \
    && cat > /etc/docker/daemon.json <<EOF
{
  "hosts": [
    "unix:///var/run/docker.sock",
    "tcp://${DOCKER_TCP_HOST}:${DOCKER_TCP_PORT}"
  ],
  "tls": false,
  "registry-mirrors": ${MIRRORS_JSON},
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "${DOCKER_LOG_MAX_SIZE}",
    "max-file": "${DOCKER_LOG_MAX_FILE}"
  }
}
EOF

# ---------- wsl.conf ----------
# Alpine 无 systemd，用 OpenRC；通过 boot.command 拉起默认 runlevel
RUN cat > /etc/wsl.conf <<EOF
[boot]
command = /sbin/openrc default

[user]
default=${WSL_DEFAULT_USER}

[automount]
enabled=${WSL_AUTOMOUNT_ENABLED}
mountFsTab=true
root=/mnt/
options=metadata,uid=${USER_UID},gid=${USER_GID},umask=0022,fmask=111,case=off

[network]
generateResolvConf=true

[interop]
enabled=${WSL_INTEROP_ENABLED}
appendWindowsPath=true
EOF

# ---------- 默认用户 ----------
RUN addgroup -g ${USER_GID} ${USERNAME} \
    && adduser -u ${USER_UID} -G ${USERNAME} -s /bin/bash -D ${USERNAME} \
    && echo "${USERNAME}:${USER_PASSWORD}" | chpasswd \
    && echo "${USERNAME} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/${USERNAME} \
    && chmod 0440 /etc/sudoers.d/${USERNAME} \
    && addgroup ${USERNAME} docker

RUN echo "root:${ROOT_PASSWORD}" | chpasswd

# ---------- 启用 OpenRC 服务 ----------
# rc-update 在构建容器内可能因 /run 未挂载而报错，用 ln 兜底
RUN mkdir -p /etc/runlevels/default /etc/runlevels/boot /etc/runlevels/sysinit \
    && (rc-update add docker default || \
        ln -sf /etc/init.d/docker /etc/runlevels/default/docker) \
    && (rc-update add containerd default || \
        ln -sf /etc/init.d/containerd /etc/runlevels/default/containerd) \
    && ln -sf /etc/init.d/networking /etc/runlevels/boot/networking 2>/dev/null || true

# ---------- 清空代理 ----------
ENV HTTP_PROXY= HTTPS_PROXY= NO_PROXY= \
    http_proxy= https_proxy= no_proxy=

CMD ["/bin/sh"]
```

---

## 📄 compose.yaml

一份文件，两套 rootfs，所有配置集中管理。

```yaml
name: wsl-docker-rootfs

x-common-args: &common-args
  TZ: Asia/Shanghai
  USERNAME: dev
  USER_UID: "1000"
  USER_GID: "1000"
  USER_PASSWORD: dev
  ROOT_PASSWORD: wsl
  DOCKER_TCP_HOST: 127.0.0.1
  DOCKER_TCP_PORT: "2375"
  DOCKER_REGISTRY_MIRRORS: "https://docker.1panel.live,https://hub.rat.dev"
  DOCKER_LOG_MAX_SIZE: 10m
  DOCKER_LOG_MAX_FILE: "3"
  WSL_DEFAULT_USER: dev
  WSL_AUTOMOUNT_ENABLED: "true"
  WSL_INTEROP_ENABLED: "true"

services:

  ubuntu-rootfs:
    build:
      context: .
      dockerfile: Dockerfile.ubuntu
      args:
        <<: *common-args
        # 系统相关
        LANG_CODE: zh_CN.UTF-8
        EXTRA_LANG: en_US.UTF-8
        # APT / Docker CE 源
        UBUNTU_MIRROR: https://mirrors.tuna.tsinghua.edu.cn/ubuntu
        UBUNTU_SECURITY_MIRROR: https://mirrors.tuna.tsinghua.edu.cn/ubuntu
        DOCKER_CE_MIRROR: https://mirrors.tuna.tsinghua.edu.cn/docker-ce/linux/ubuntu
        # 构建时代理（按需取消注释）
        # HTTP_PROXY: http://192.168.1.100:7890
        # HTTPS_PROXY: http://192.168.1.100:7890
    image: wsl-docker-rootfs:ubuntu
    container_name: wsl-rootfs-ubuntu
    command: ["/bin/bash"]

  alpine-rootfs:
    build:
      context: .
      dockerfile: Dockerfile.alpine
      args:
        <<: *common-args
        # Alpine 源
        ALPINE_MIRROR: https://mirrors.tuna.tsinghua.edu.cn/alpine
        ALPINE_VERSION: v3.20
        # 构建时代理（按需取消注释）
        # HTTP_PROXY: http://192.168.1.100:7890
        # HTTPS_PROXY: http://192.168.1.100:7890
    image: wsl-docker-rootfs:alpine
    container_name: wsl-rootfs-alpine
    command: ["/bin/sh"]
```

YAML 锚点 `&common-args` / `<<: *common-args` 让两份构建共享同一批通用参数，只需在 `x-common-args` 处改一次。

---

## 📄 scripts/export-rootfs.sh

一键构建、创建容器、导出 tar、清理。

```bash
#!/usr/bin/env bash
# 用法: ./scripts/export-rootfs.sh [输出目录]
set -euo pipefail

OUT_DIR="${1:-./dist}"
mkdir -p "${OUT_DIR}"

cd "$(dirname "$0")/.."

echo "==> 构建两个镜像"
docker compose build

echo "==> 创建容器"
docker compose create

echo "==> 导出 rootfs"
for name in wsl-rootfs-ubuntu wsl-rootfs-alpine; do
  short="${name#wsl-rootfs-}"
  echo "    - ${name} -> ${OUT_DIR}/rootfs-${short}.tar"
  docker export "${name}" -o "${OUT_DIR}/rootfs-${short}.tar"
  gzip -9 "${OUT_DIR}/rootfs-${short}.tar"
done

echo "==> 清理容器"
docker compose rm -f

echo
echo "完成。产物:"
ls -lh "${OUT_DIR}"
```

执行：

```bash
chmod +x scripts/export-rootfs.sh
./scripts/export-rootfs.sh
```

产物：

```
dist/
├── rootfs-ubuntu.tar.gz
└── rootfs-alpine.tar.gz
```

---

## 🐧 导入 WSL

在管理员 PowerShell 中：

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

---

## ✅ 启动与验证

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

Alpine 版没有 systemd，PID 1 是 WSL 的 `/init`，OpenRC 由 `wsl.conf` 的 `boot.command` 拉起，Docker 服务由 OpenRC 管理。

---

## 🔍 两版差异速查

| 维度 | Ubuntu 版 | Alpine 版 |
|---|---|---|
| 基础镜像 | `ubuntu:24.04` | `alpine:3.20` |
| init 系统 | systemd | OpenRC |
| 服务管理 | `systemctl` | `rc-service` / `rc-update` |
| 包管理 | apt | apk |
| Docker 来源 | Docker 官方 CE 源 | Alpine community 仓库 |
| rootfs 体积 | ~300MB+ | ~100MB 左右 |
| 默认 shell | bash | bash（已装） |
| WSL 启动命令 | `systemd=true` | `boot.command = /sbin/openrc default` |

---

## 💡 注意事项

- **Alpine 的 docker 版本** 由 Alpine 仓库决定，通常是稳定版，但可能比 Docker 官方最新版略旧。如果一定要用最新 Docker CE，可以再加一个 Alpine 的 Docker CE 源（`https://download.docker.com/linux/alpine/v3.20`），不过目前 community 仓库已足够。
- **OpenRC 在 WSL 中的行为**：`boot.command` 会在 WSL 启动时执行一次，`openrc default` 完成后会退出，服务作为后台进程继续运行。这是 WSL + Alpine 的常见做法。
- **镜像加速地址**：默认给的 `docker.1panel.live` 和 `hub.rat.dev` 可能随时失效，建议替换为自己可用的地址，或直接改成公司内网 registry mirror。
- **两份 rootfs 互不干扰**，可同时导入 WSL，各自独立运行 Docker 守护进程，使用不同的 TCP 端口即可（若需要同时跑两个，把其中一个的 `DOCKER_TCP_PORT` 改成 2376）。
- **代理只在构建阶段生效**，导入后 WSL 环境干净，不会继承 `HTTP_PROXY`。

---

## 🔧 WSL2 mirrored 模式下 Docker 端口访问

### 问题

WSL2 `networkingMode=mirrored` 下, Windows `localhost` 流量经 `loopback0` 接口投递到 WSL。Docker 默认用 iptables DNAT 转发发布端口, 但经 `loopback0` 进来的 `127.0.0.0/8` 包被 DNAT 后回程路由异常, 导致 Windows 侧连接超时。

### 内置修复

rootfs 已内置以下修复, 无需手动操作:

1. **`daemon.json` 启用 `userland-proxy: true`** — 让 `docker-proxy` 接管连接
2. **`/usr/local/sbin/wsl-docker-host-access.sh`** — 在 iptables nat PREROUTING 顶部插入 RETURN 规则, 跳过 Docker DNAT, 改由 `docker-proxy` 处理
3. **开机自启服务** — Alpine 用 OpenRC (`/etc/init.d/wsl-docker-host-access`), Ubuntu 用 systemd (`wsl-docker-host-access.service`), 以 `--watch` 模式持续维护规则
4. **`net.ipv4.ip_forward=1`** — 通过 sysctl 持久化
5. **Ubuntu docker.service drop-in** — 移除 systemd 默认的 `-H fd://` 避免与 `daemon.json` 的 `hosts` 冲突

### IPv6 `::1` 限制 (无法在 rootfs 层修复)

Windows `localhost` 优先解析为 IPv6 `::1`。WSL2 mirrored 模式将 `::1` 包经 `loopback0` 投递, 但 **Linux 内核 `ipv6_rcv()` 对非环回接口 (`loopback0` 无 `IFF_LOOPBACK` 标志) 上的 `::1` 包硬编码丢弃**, 在 netfilter 之前发生, 无法用 sysctl/iptables 绕过。

**影响**:
- `127.0.0.1:port` — ✅ 正常 (WSL2 设 `route_localnet=1`)
- `localhost:port` (浏览器/curl) — ✅ 可用 (Happy Eyeballs: `::1` 失败后回退 `127.0.0.1`, 延迟约 0.2s)
- `localhost:port` (无 Happy Eyeballs 的客户端, 如 .NET `Invoke-WebRequest`) — ❌ 超时

**彻底解决方案** (Windows 侧操作): 编辑 `C:\Windows\System32\drivers\etc\hosts`, 将 `127.0.0.1 localhost` 置于 `::1 localhost` 之前, 使 Windows 优先使用 IPv4。