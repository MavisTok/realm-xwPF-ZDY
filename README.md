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
curl -fsSL https://raw.githubusercontent.com/MavisTok/realm-xwPF-ZDY/main/install.sh | bash
```

安装后运行 `dog` 打开菜单，选择 **8** 管理本机节点。日后运行 `dog update` 更新。

安装器按需补装 233boy 和 sing-box，默认不创建节点。[只安装流量监控或从旧版升级](docs/port-traffic-dog-README.md#upgrade)

## Telegram 多设备管理

选一台服务器作为主控，**只在主控机配置机器人**。运行 `dog`，选 **7 → 1 → 1** 填写机器人信息，再选 **7 → 3 → 1** 授权管理员的个人 Telegram ID。[配置步骤](docs/port-traffic-dog-README.md#telegram通知配置)

1. 私聊机器人，打开 `/devices` → **添加设备**，或发送 `/adddevice hk 192.0.2.10 22`。将示例中的设备名、地址和 SSH 端口换成自己的。
2. 点击 **复制接入命令**，在目标机的 root 终端执行。目标机需允许 root 通过 SSH 公钥登录。命令会自动安装流量狗并配置专用密钥。
3. 在 **5 分钟内**把目标机输出的 `DOG1.` 开头的整行配对码发回私聊，点 **打开设备**。

目标机已安装流量狗，且主控已配置 SSH 密钥并核验过主机身份时，第 1 步后可点 **已有 SSH 授权，直接添加**。请勿在聊天中发送密码、私钥或 Bot Token。[接入条件与排障](docs/port-traffic-dog-README.md#devices)

| 管理对象 | 管理员私聊命令 |
| --- | --- |
| 主控机 | `/status` 查看流量，`/nodes` 管理节点，`/realm` 管理转发 |
| 远程设备 `hk` | `/device hk` 查看流量和管理节点，`/realm hk` 管理转发 |

[节点增删与暂停](docs/port-traffic-dog-README.md#nodes) · [用户授权](docs/port-traffic-dog-README.md#access) · [全部命令](docs/port-traffic-dog-README.md#commands)

<a id="realm"></a>

## Realm 转发（可选）

在需要转发的服务器上单独安装 Realm。

```bash
curl -fsSL https://raw.githubusercontent.com/MavisTok/realm-xwPF-ZDY/main/xwPF.sh | bash -s install
```

运行 `pf`，选择 **2 → 2** 添加转发规则。普通中转也可在 [Telegram 面板](docs/port-traffic-dog-README.md#realm-control)中管理。隧道、负载均衡、链路测试和离线安装见 [Realm 指南](docs/realm.md)。

---

基于 [zywe03/realm-xwPF](https://github.com/zywe03/realm-xwPF) · [MIT 许可](LICENSE)
