<p align="center">
  <img src="docs/port-traffic-dog.png" width="108" alt="端口流量狗">
</p>

<h1 align="center">端口流量狗 · Realm xwPF</h1>

<p align="center">
  用一个 Telegram 机器人管理多台服务器的端口流量、sing-box 节点和 Realm 转发。
</p>

<p align="center">
  <a href="docs/port-traffic-dog-README.md">流量狗手册</a> ·
  <a href="docs/realm.md">Realm 指南</a> ·
  <a href="CHANGELOG.md">更新日志</a> ·
  <a href="https://github.com/MavisTok/realm-xwPF-ZDY/releases">下载发布包</a> ·
  <a href="docs/README_EN.md">English</a>
</p>

## 快速安装

**[只装 Realm 转发](#realm) · [安装流量狗](#dog) · [国内服务器无法访问 GitHub](#offline) · [旧版升级](#upgrade)**

以下命令适用于 Debian 11+ / Ubuntu 22.04+（systemd），在服务器的 **root Bash 终端**执行。任选一段完整复制。命令优先读取 `/root` 下同名压缩包，否则从 GitHub 下载 [v1.9.3](https://github.com/MavisTok/realm-xwPF-ZDY/releases/tag/v1.9.3)，SHA256 不匹配就停止。在线下载需 `curl` 和 CA 证书。

<a id="realm"></a>

### 只装 Realm 转发（`pf`）

不安装流量狗、Telegram 机器人或 sing-box。已有 `/usr/local/bin/pf` 时，先确认它不是其他程序。

```bash
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  cd "$work"
  if [ -f /root/xwPF.tar.gz ]; then
    cp /root/xwPF.tar.gz .
  else
    curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 2 -o xwPF.tar.gz https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/v1.9.3/xwPF.tar.gz
  fi
  echo 'b91ee3cb8e52e185773ebff0547e0ce06481f5c0d58f17706076df9bc9bdea0d  xwPF.tar.gz' | sha256sum -c -
  tar -xzf xwPF.tar.gz --no-same-owner --no-same-permissions
  bash ./xwPF.sh install
)
```

看到「离线安装请输入对应版本的官方压缩包路径」时，**在线安装直接回车**，离线安装输入下方的 Realm 包路径。装好后运行 `pf`，选择 **2 → 2** 添加转发规则。[Realm 指南](docs/realm.md)

<a id="dog"></a>

### 安装端口流量狗（`dog`）

默认只装流量狗，不启动 Realm 转发。需要同时检查并补装 233boy 和 sing-box 时，删除最后一条命令的 `--dog-only`。装好后运行 `dog`。

```bash
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  cd "$work"
  pkg=port-traffic-dog.tar.gz
  sha=c8d44606bf723e62c81f27c15fd3a22047b5f34039e62f7fee2fd752048f31c1
  if [ -f "/root/$pkg" ]; then
    cp "/root/$pkg" .
  else
    curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 2 -o "$pkg" "https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/v1.9.3/$pkg"
  fi
  echo "$sha  $pkg" | sha256sum -c -
  tar -xzf "$pkg" --no-same-owner --no-same-permissions
  printf 'v1.9.3 %s\n' "$sha" > release.pin
  bash ./install.sh --local --dog-only
)
```

<a id="offline"></a>

### 国内服务器无法访问 GitHub

在能访问 GitHub 的电脑上下载下列文件，用 SFTP 上传到服务器 `/root/`，**保留原文件名，不要解压**。然后在服务器执行上面对应的命令，不需要第三方镜像。

- **只装流量狗**：上传 [port-traffic-dog.tar.gz](https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/v1.9.3/port-traffic-dog.tar.gz)，执行 [流量狗命令](#dog)，保留 `--dog-only`。
- **只装转发**：上传 [xwPF.tar.gz](https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/v1.9.3/xwPF.tar.gz) **和** 下表中对应的 Realm v2.9.6 压缩包。执行 [转发命令](#realm)，提示离线路径时粘贴最后一列，**不要直接回车**。安装器会校验 Realm 包。

| 服务器执行 `uname -m` | 下载一个 Realm 包 | 离线安装时输入 |
| --- | --- | --- |
| `x86_64` | [Intel / AMD 64 位](https://github.com/zhboner/realm/releases/download/v2.9.6/realm-x86_64-unknown-linux-musl.tar.gz) | `/root/realm-x86_64-unknown-linux-musl.tar.gz` |
| `aarch64` | [ARM 64 位](https://github.com/zhboner/realm/releases/download/v2.9.6/realm-aarch64-unknown-linux-musl.tar.gz) | `/root/realm-aarch64-unknown-linux-musl.tar.gz` |
| `armv7l` 或 `arm` | [ARMv7](https://github.com/zhboner/realm/releases/download/v2.9.6/realm-armv7-unknown-linux-musleabihf.tar.gz) | `/root/realm-armv7-unknown-linux-musleabihf.tar.gz` |
| `armv6l` | [ARMv6](https://github.com/zhboner/realm/releases/download/v2.9.6/realm-arm-unknown-linux-musleabihf.tar.gz) | `/root/realm-arm-unknown-linux-musleabihf.tar.gz` |

本地上传只解决 GitHub 下载问题。缺少系统依赖时仍需可用的 APT 源；完全断网请提前装好依赖。Telegram 控制和在线更新仍需分别访问 Telegram 和 GitHub。升级或迁移前请先[备份并核实来源](docs/security.md)。

<a id="upgrade"></a>

## 更新流量狗

从 v1.9.3 起，`dog` 主菜单 **5**、`dog update`、`dog upgrade` 和 Telegram `/update` 默认通过 GitHub `releases/latest` 查询最新正式版，使用 API 返回的完整包资产 `digest` 校验 SHA256。默认更新拒绝降级，查询失败不回退到旧 `release.pin`。在线安装成功后同步该文件。

旧版需先在每台机器上显式升级一次。支持指定版本的安装可用 `dog update --release vX.Y.Z SHA256 --dog-only`，将版本和摘要替换为已核实的值。[迁移步骤](docs/security.md#repair-pin) · [更新方式对比](docs/port-traffic-dog-README.md#upgrade)

## Telegram 多设备管理

**只在主控机配置机器人**。新机器人可先用 `dog security ids` 查询个人 ID。运行 `dog`，选 **7 → 1 → 1** 填写机器人信息，再选 **7 → 3 → 1** 授权管理员。[配置步骤](docs/port-traffic-dog-README.md#telegram通知配置)

**安全检查**　主控和各设备升级到 1.9 后，在对应服务器执行 `dog security status`。发现异常时用 `dog security lock` 暂停本机 Telegram 收发、Webhook 和设备代理。[防护范围与解锁](docs/port-traffic-dog-README.md#security)

<a id="botfather"></a>

<details>
<summary><strong>配置 BotFather 命令菜单（点击展开复制）</strong></summary>

私聊 [@BotFather](https://t.me/BotFather)，发送 `/setcommands`，选择你的机器人，把下面整段一次性发给它。命令名前不用加 `/`。配置菜单不会授予管理权限。

```text
start - 打开管理面板
menu - 返回主页
status - 查看流量总览
list - 查看监控端口
port - 查询指定端口
add - 添加端口监控
quota - 设置流量配额
rate - 设置带宽限制
expiry - 设置到期日期
nodes - 管理本机节点
addnode - 添加本机节点
devices - 管理多台服务器
adddevice - 接入新设备
realm - 管理 Realm 转发
update - 升级流量狗
version - 查看版本和任务进度
users - 管理用户授权
id - 查看我的 Telegram ID
help - 查看命令用法
cancel - 取消当前输入
```

配置后回到自己的机器人私聊，发送 `/menu`。命令菜单的作用见 [Telegram 说明](https://core.telegram.org/bots/features#botfather)。

</details>

### 接入远程设备

1. 私聊机器人，打开 `/devices` → **添加设备**，或发送 `/adddevice hk 192.0.2.10 22`。将示例中的设备名、地址和 SSH 端口换成自己的。
2. 复制机器人发来的整段命令，在目标机 root 终端执行。在线接入会自动下载并校验完整发布包，安装成功后同步 `release.pin`，无需预先下载 `install.sh`。主控无可信发布目标时，仅提供已装流量狗的接入命令。目标机需允许 root 通过 SSH 公钥登录。
3. 在 **5 分钟内**把目标机输出的 `DOG1.` 开头的整行配对码发回私聊，点 **打开设备**。

目标机已安装流量狗，且主控已配置 SSH 密钥并核验过主机身份时，第 1 步后可点 **已有 SSH 授权，直接添加**。已有授权可能授予完整 root 权限，优先使用专用密钥配对。请勿在聊天中发送密码、私钥或 Bot Token。[接入条件与排障](docs/port-traffic-dog-README.md#devices)

### 管理员私聊速查

| 操作 | 主控机 | 远程设备 `hk` |
| --- | --- | --- |
| 流量与节点 | `/status`、`/nodes` | `/device hk` |
| 升级流量狗 | `/update` | `/update hk` |
| 查看版本与进度 | `/version` | `/version hk` |
| 管理转发 | `/realm` | `/realm hk` |

升级前请核对设备名和目标版本并点击确认。版本或摘要变化时需重新确认。TG 升级只更新流量狗，保留配置和节点。

[节点增删与暂停](docs/port-traffic-dog-README.md#nodes) · [用户授权](docs/port-traffic-dog-README.md#access) · [全部命令](docs/port-traffic-dog-README.md#commands)

## 用 Telegram 管理 Realm 转发（可选）

在 Telegram 发送 `/realm` 或 `/realm hk`。新服务器可直接点 **安装 Realm**，已有服务可在面板里增删、编辑、暂停或启用普通中转规则。

例如，发送 `/realm hk add 8443 example.org 443 tcp` 会预览在设备 `hk` 上从 `8443` 到 `example.org:443` 的 TCP 转发。确认后生效，若服务已停止，请再点 **启动 Realm**。[转发命令与示例](docs/port-traffic-dog-README.md#realm-control)

也可在目标机已校验的完整包或 xwPF 包目录中执行 `bash ./xwPF.sh install`。

运行 `pf`，选择 **2 → 2** 添加转发规则。隧道、负载均衡、链路测试和离线安装见 [Realm 指南](docs/realm.md)。

---

基于 [zywe03/realm-xwPF](https://github.com/zywe03/realm-xwPF) · [MIT 许可](LICENSE)
