# 1.9.1 安全安装与迁移

适用于 Debian 11+ 或 Ubuntu 22.04+ 的 systemd 主机，使用 root 终端。流量狗需要 nftables 和 Python 3.9+。升级前请保留独立管理通道，在维护窗口内备份 root 的 crontab、现有服务定义、程序、证书以及 `/etc/port-traffic-dog`、`/etc/realm`、`/etc/sing-box`（含隐藏文件和权限）。备份含明文凭据，请离线加密保管。

## 先核对来源

只用经审核的代码或 [Releases](https://github.com/MavisTok/realm-xwPF-ZDY/releases) 中已核实的版本。通过可信的独立渠道取得对应文件的 SHA256。随包提供的 `SHA256SUMS` 可用于检查传输，清单尚未签名。同一下载源提供的文件和清单可能一起被替换。不要从分支直接执行脚本，也不要使用旧版内置更新器进行首次迁移。

使用 Bash，在只允许 root 写入的目录中准备 `port-traffic-dog.tar.gz`。以下示例将独立核对的 64 位小写十六进制摘要读入 `DOG_SHA256`。校验失败立即停止。

```bash
read -r -p '完整包 SHA256 > ' DOG_SHA256
(
    set -eu
    umask 077
    [[ $DOG_SHA256 =` ^[a-f0-9]{64}$ ]]
    printf '%s  port-traffic-dog.tar.gz\n' "$DOG_SHA256" | sha256sum -c -
    mkdir dog-verified
    tar -xzf port-traffic-dog.tar.gz --no-same-owner --no-same-permissions -C dog-verified
    cd dog-verified
    bash ./install.sh --local --dog-only
)
```

省略 `--dog-only` 可检查并按需补装 233boy 与 sing-box。`--local` 使用解压后的代码，不再校验目录内容。缺少系统依赖、代理程序或 Realm 二进制时仍可能需要联网。仅安装 xwPF 时，按同样流程用独立的摘要核对 `xwPF.tar.gz`，在新的空目录解压，然后执行 `bash ./xwPF.sh install`。完整包也包含此脚本。

## 固定下一次升级目标

在线模式需要已发布的目标版本。只使用已单独校验的 `install.sh`，以 `bash ./install.sh --release "$TAG" "$DOG_SHA256" --dog-only` 安装。`TAG` 采用 `v主版本.次版本.修订号` 格式。已迁移的机器可用 `dog update --release "$TAG" "$DOG_SHA256" --dog-only` 执行单次更新。摘要对应完整包。

要使用 `dog upgrade`、菜单更新或 Telegram 的 `/update`，先在每台目标机本地指定下一个可信版本。每次变更版本都需要重新核对摘要。下面命令假定已设置 `TAG` 和 `DOG_SHA256`，且配置目录由 root 独占。

```bash
(
    set -eu
    umask 077
    [[ $TAG =` ^v[0-9]+\.[0-9]+\.[0-9]+$ && $DOG_SHA256 =` ^[a-f0-9]{64}$ ]]
    cd /etc/port-traffic-dog
    tmp=$(mktemp .pin.XXXXXXXX)
    printf '%s %s\n' "$TAG" "$DOG_SHA256" > "$tmp"
    chown root:root "$tmp"
    chmod 600 "$tmp"
    mv -Tf "$tmp" release.pin
)
```

缺少目标或校验失败时更新中止。Telegram 预览和执行会再次比对目标。在线安装生成的接入命令需要先在目标机当前目录放置已核验的 `install.sh`。本地安装生成的接入命令要求目标机已安装新版流量狗。优先用 `DOG1.` 配对。已有 SSH 授权可能提供完整 root 权限，连接会忽略 SSH 配置文件和别名。

## 服务迁移与验证

1. 执行 `dog --version`、`dog --check-deps`、`dog security status` 并核对 `crontab -l`。升级流量狗本身不会自动迁移已运行的转发服务。
2. 检查 `systemctl cat realm sing-box`、运行参数、证书和密钥路径。专用用户只读配置，不能访问 `/root`。需要 TUN、透明代理、额外文件写入或自定义能力的服务请单独评估。不要放宽流量狗私钥目录的权限。
3. 如已安装 xwPF，先暂停旧的故障转移定时器，在已核实的新包中运行 `bash ./xwPF.sh install`，核对规则、健康检查脚本和服务状态后再恢复原有定时器。Realm 二进制只接受 `lib/core.sh` 固定版本和架构的摘要。systemd 使用专用用户，OpenRC 仍沿用原权限模型。
4. 新装的 sing-box 默认降权。原版 1.9.0 托管服务可显式运行 `bash /opt/port-traffic-dog/current/notifications/install-singbox.sh --harden-existing`。该操作会改变文件属组与权限并重启运行中的服务。自定义单元或附加配置会被拒绝。启动检查失败会尝试恢复原服务定义，文件权限需按备份单独恢复。
5. 分别检查 `systemctl show realm sing-box -p User -p Group -p CapabilityBoundingSet -p NoNewPrivileges`、`journalctl -u realm -u sing-box -n 80`，核对监听端口、实际转发和定时任务。失败时停止受影响服务，从升级前备份恢复匹配的程序、配置、文件权限与服务定义，执行 `systemctl daemon-reload` 后按原状态启动并复测。

## 配置与通知

- 备份文件权限为 `0600`，默认清除通知凭据与管理授权。只有输入「包含凭据」才会保存明文。设备登记与私钥始终不导出。
- 只导入可信配置。流量狗按白名单恢复配置及统计数据，保留本机设备、锁与发布目标，重新生成监控规则。导入后请核对通知地址，重新启用推送并授权管理员。xwPF 只恢复已校验规则，内核参数、管理状态和健康状态不随包覆盖。
- Telegram 反代与 Webhook 只接受 HTTPS，默认拒绝私网和回环地址。确有需要时在本机使用 `dog security --allow-private-proxy`，该选项同时影响两种渠道。用 `dog security --deny-private-proxy` 撤销。链路本地地址始终禁止。`dog security lock` 会阻止新的 Webhook 请求、Telegram 收发和设备代理，已经发出的请求不会被撤销。

## 维护者验证

运行 `bash tests/check.sh` 做本地回归，使用 `python3 -I tools/package.py v1.9.1` 构建两个程序包、安装器和 `SHA256SUMS`。推送与程序版本一致的版本标签会触发发布工作流。发布前应另在隔离 Linux 测试机验证转发、权限、定时任务、升级和回退。
