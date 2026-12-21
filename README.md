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
  <a href="https://github.com/MavisTok/realm-xwPF-ZDY/raw/refs/heads/main/port-traffic-dog-tg.tar.gz">下载流量狗</a> ·
  <a href="docs/README_EN.md">English</a>
</p>

## 一键安装与更新

在 **Debian 11+** 或 **Ubuntu 22.04+** 的 root 终端执行。系统需使用 systemd 并已安装 curl。

```bash
curl -q -fsSL --proto '=https' --proto-redir '=https' https://raw.githubusercontent.com/MavisTok/realm-xwPF-ZDY/main/install.sh | bash
```

安装后运行 `dog` 打开菜单，选择 **8** 管理本机节点。**仅升级流量狗**用 `dog upgrade`，需要同时检查 233boy 用 `dog update`。

从 1.7 升级时，先在主控和各目标机执行一次 `dog update --dog-only`。更早版本若没有更新命令，重新运行上方安装命令。1.8 及以上版本可在 Telegram 里更新。

安装器按需补装 233boy 和 sing-box，默认不创建节点。[只安装流量监控或从旧版升级](docs/port-traffic-dog-README.md#upgrade)

## Telegram 多设备管理

**只在主控机配置机器人**。新机器人可先用 `dog security ids` 查询个人 ID。运行 `dog`，选 **7 → 1 → 1** 填写机器人信息，再选 **7 → 3 → 1** 授权管理员。[配置步骤](docs/port-traffic-dog-README.md#telegram通知配置)

**安全检查**　主控和各设备升级到 1.9 后，在对应服务器执行 `dog security status`。发现异常时用 `dog security lock` 暂停本机 Telegram 收发和设备代理。[防护范围与解锁](docs/port-traffic-dog-README.md#security)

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
2. 点击 **复制接入命令**，在目标机的 root 终端执行。目标机需允许 root 通过 SSH 公钥登录。命令会自动安装流量狗并配置专用密钥。
3. 在 **5 分钟内**把目标机输出的 `DOG1.` 开头的整行配对码发回私聊，点 **打开设备**。

目标机已安装流量狗，且主控已配置 SSH 密钥并核验过主机身份时，第 1 步后可点 **已有 SSH 授权，直接添加**。请勿在聊天中发送密码、私钥或 Bot Token。[接入条件与排障](docs/port-traffic-dog-README.md#devices)

### 管理员私聊速查

| 操作 | 主控机 | 远程设备 `hk` |
| --- | --- | --- |
| 流量与节点 | `/status`、`/nodes` | `/device hk` |
| 升级流量狗 | `/update` | `/update hk` |
| 查看版本与进度 | `/version` | `/version hk` |
| 管理转发 | `/realm` | `/realm hk` |

升级前请核对设备名并点击确认。TG 升级只更新流量狗，保留配置和节点。

[节点增删与暂停](docs/port-traffic-dog-README.md#nodes) · [用户授权](docs/port-traffic-dog-README.md#access) · [全部命令](docs/port-traffic-dog-README.md#commands)

<a id="realm"></a>

## Realm 转发（可选）

在 Telegram 发送 `/realm` 或 `/realm hk`。新服务器可直接点 **安装 Realm**，已有服务可在面板里增删、编辑、暂停或启用普通中转规则。

例如，发送 `/realm hk add 8443 example.org 443 tcp` 会预览在设备 `hk` 上从 `8443` 到 `example.org:443` 的 TCP 转发。确认后生效，若服务已停止，请再点 **启动 Realm**。[转发命令与示例](docs/port-traffic-dog-README.md#realm-control)

也可在目标机的 root 终端安装。

```bash
curl -q -fsSL --proto '=https' --proto-redir '=https' https://raw.githubusercontent.com/MavisTok/realm-xwPF-ZDY/main/xwPF.sh | bash -s install
```

运行 `pf`，选择 **2 → 2** 添加转发规则。隧道、负载均衡、链路测试和离线安装见 [Realm 指南](docs/realm.md)。

---

基于 [zywe03/realm-xwPF](https://github.com/zywe03/realm-xwPF) · [MIT 许可](LICENSE)
