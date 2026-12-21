# Realm 转发指南

[返回首页](../README.md) · [在线安装](../README.md#realm) · [离线安装](#offline) · [Telegram 管理](port-traffic-dog-README.md#realm-control) · [English](README_EN.md)

使用流量狗 1.8 或更新版本时，管理员可以在 Telegram 发送 `/realm install`，或用 `/realm hk install` 在已登记的设备上首次安装 Realm。用 `/version hk` 查看该设备的进度。已有配置或程序时，请通过终端检查和更新。

安装 xwPF 后，在需要转发流量的服务器上运行 `pf`。如果只需要统计流量、管理配额或操作 sing-box 节点，可以直接使用[端口流量狗](port-traffic-dog-README.md)。

## 添加第一条规则

假设客户端连接中转机的 `8443` 端口，希望由中转机把 TCP 流量转发到业务服务器的 `443` 端口。

1. 在中转机运行 `pf`，选择 **2. 转发配置管理 → 2. 添加新配置 → 1. 中转服务器**。
2. 将监听端口设为 `8443`，填写业务服务器的实际地址和目标端口 `443`。选择 **仅 TCP**，使用标准转发。
3. 保存后，脚本会重新生成配置并重启 Realm。确认防火墙和云安全组允许预期来源访问 `8443`，再从客户端连接中转机验证业务是否正常。

如果已在 Telegram 中接入这台设备，也可以发送 `/realm hk`，选择 **添加中转**，输入 `8443 example.org 443 tcp`。请替换设备名和目标域名，并在确认页核对目标。若服务已停止，发送 `/realm hk start` 并确认。更多示例见[转发命令速查](port-traffic-dog-README.md#realm-control)。

<details>
<summary>查看 pf 菜单截图</summary>

![xwPF 主菜单](xwpf主脚本.gif)

</details>

## 常用操作

| 要做的事 | 在 `pf` 中选择 |
| --- | --- |
| 安装或更新程序和脚本 | **1** |
| 导出配置包、恢复配置或导入原生 Realm 配置 | **2 → 1** |
| 新增或编辑规则 | **2 → 2** 新增，**2 → 3** 编辑 |
| 删除或暂停规则 | **2 → 4** 删除，**2 → 5** 启用或禁用 |
| 管理负载均衡 | **2 → 6** |
| 配置 MPTCP 或 Proxy Protocol | **2 → 7** 配置 MPTCP，**2 → 8** 配置 Proxy Protocol |
| 管理服务 | **3** 重启，**4** 停止，**5** 查看日志 |
| 安装或打开流量狗 | **6** |
| 测试中转链路 | **7** |
| 卸载 | **8** |

> `pf` 重启服务时会根据 `/etc/realm/rules/` 重新生成 `config.json`。手动修改运行配置可能在下次重启时丢失。已有原生配置时，请先备份，再通过 **2 → 1 → 3** 识别并导入。

## 选择转发方式

| 场景 | 部署方式 |
| --- | --- |
| 只需把端口转发到现有服务 | 在中转机运行 Realm，业务服务器保留现有服务 |
| 需要在中转机和出口机之间建立隧道 | 两端都运行 Realm，分别配置中转和服务端角色 |
| 同一端口有多个出口 | 设置多个目标，在负载均衡菜单选择分配策略 |

<details>
<summary>单端转发示意图</summary>

中转机按监听地址和端口转发流量。标准转发保留业务协议，应用层加密由客户端和业务服务处理。链式代理则由各跳代理程序处理连接和出站策略。

![单端转发架构](单端转发架构.png)

</details>

<details>
<summary>双端隧道示意图</summary>

中转机将连接发往出口机上的 Realm，出口机再转发至业务端口。使用 TLS、WebSocket 或两者组合时，两端的传输方式、域名及相关参数需要匹配。仅 UDP 规则使用标准转发，脚本会跳过 WebSocket 和 TLS 选项。

![双端隧道架构](双端隧道架构.png)

</details>

<details>
<summary>多出口、负载均衡与故障转移</summary>

**轮询**按顺序分配连接，可设置权重。**IP 哈希**按来源 IP 选择出口，目标集合不变时，同一来源通常会使用同一出口。

![单个中转机连接多个出口](负载均衡.png)

![前置服务器经多个中转机连接同一出口](前置多中转单落地.png)

启用故障转移后，`xwFailover.sh` 使用 TCP 连通性检查判断目标状态。当前 systemd 定时器设置为开机 1 分钟后启动，之后按 7 秒间隔触发。默认连续失败 2 次标记故障。恢复需要连续成功 2 次，且距故障开始已满 120 秒。仅提供 UDP 的服务不适合用 TCP 检查判断可用性。

</details>

<details>
<summary>多 IP、多网卡和 MPTCP</summary>

可以为中转机指定入口和出口使用的 IP 或网卡。MPTCP 端点描述可供连接使用的地址和网络接口。启用前先核对两端内核支持和路由，运行 `ip mptcp endpoint show` 查看端点。

</details>

## 链路测试

在 `pf` 中选择 **7**。先在目标机启动测试服务端，再在中转机使用客户端模式，填写目标地址和端口。测速会消耗实际流量，测试结束后请关闭不再使用的测试服务。

<details>
<summary>如何阅读测试报告</summary>

| 报告项目 | 重点看什么 |
| --- | --- |
| 路由和 BGP 信息 | 实际经过的网络、自治系统及上游关系 |
| TCP | 分开比较上行与下行带宽，并结合重传次数判断稳定性 |
| UDP | 对照发送量、丢包率和抖动，判断实时业务受到的影响 |

例如，旧版示例报告的 TCP 上行为 220 Mbps，下行为 10 Mbps。对应的重传次数分别为 0 和 5,712。只看上行峰值会漏掉下行问题。比较不同线路时，请固定目标、测试时长和方向。

</details>

<a id="offline"></a>

## 离线安装

目标机无法访问 GitHub 时，先在联网设备上准备以下文件。目标机需预装 Bash、`curl`、`wget`、`tar`、`grep`、`cut`、`bc` 和 `jq`。测速等按需下载的功能还需要相应脚本和依赖。

1. 下载本仓库的 [xwPF.sh](../xwPF.sh) 和 [lib 目录](../lib) 中的全部模块。将脚本放到 `/usr/local/bin/xwPF.sh`，将 `core.sh`、`rules.sh`、`server.sh`、`realm.sh` 和 `ui.sh` 放到 `/usr/local/bin/lib/`。
2. 在目标机执行 `uname -m`，按下表从 [Realm Releases](https://github.com/zhboner/realm/releases/latest) 下载对应压缩包，上传到目标机的独立临时目录。
3. 在目标机执行下方命令，选择 **1**。如果提示更新脚本，输入 `n`。出现离线安装提示时，输入压缩包的完整路径。

| `uname -m` | 压缩包 |
| --- | --- |
| `x86_64` | `realm-x86_64-unknown-linux-musl.tar.gz` |
| `aarch64` | `realm-aarch64-unknown-linux-musl.tar.gz` |
| `armv7l` 或 `arm` | `realm-armv7-unknown-linux-musleabihf.tar.gz` |
| `armv6l` | `realm-arm-unknown-linux-musleabihf.tar.gz` |

```bash
chmod +x /usr/local/bin/xwPF.sh
ln -s /usr/local/bin/xwPF.sh /usr/local/bin/pf
bash /usr/local/bin/xwPF.sh
```

若 `/usr/local/bin/pf` 已存在，先核对它的指向，避免覆盖其他程序。

## 常用文件

| 路径 | 用途 |
| --- | --- |
| `/usr/local/bin/realm` | Realm 主程序 |
| `/etc/realm/manager.conf` | 管理脚本状态 |
| `/etc/realm/rules/rule-*.conf` | 各条转发规则 |
| `/etc/realm/config.json` | Realm 运行配置 |
| `/etc/realm/health/health_status.conf` | 故障转移健康状态 |
| `/etc/realm/` 下的 `xwFailover.sh`、`speedtest.sh`、`xw_realm_OCR.sh` | 按需下载的故障转移、测速及配置导入脚本 |
| `/etc/systemd/system/realm.service` 或 `/etc/init.d/realm` | systemd 或 OpenRC 的服务定义 |
| `/etc/sysctl.d/90-enable-MPTCP.conf` | 启用 MPTCP 时生成的内核参数 |

[返回首页](../README.md) · [Realm 上游项目](https://github.com/zhboner/realm)
