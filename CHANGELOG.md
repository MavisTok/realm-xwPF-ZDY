# 端口流量狗更新日志

## 1.9.3

- 主菜单 **5**、`dog update`、`dog upgrade` 和 Telegram `/update` 默认通过 GitHub `releases/latest` 查询最新正式版，按 API 返回的资产 `digest` 校验完整包 SHA256。拒绝自动降级，查询失败不回退旧 pin。
- Telegram 升级需确认，版本或摘要变化时需重新确认。在线安装成功后同步 `/etc/port-traffic-dog/release.pin`。
- 保留 `dog update --release vX.Y.Z SHA256 --dog-only`。旧版主控和被管机需分别[显式升级一次](docs/security.md#repair-pin)。

## 1.9.2

- Telegram 在线添加设备时，复制整段命令即可下载并校验完整发布包、安装流量狗并生成配对码，无需预先准备 `install.sh`。仅在线接入面板允许复制代码块，请勿转发。
- 在线安装使用已校验的版本和 SHA256 初始化缺失的 `/etc/port-traffic-dog/release.pin`，保留已有升级目标。主控无已安装版本记录时也可使用本机配置的可信目标生成接入命令。
- 已安装 1.9.1 的设备可补齐缺失的升级配置，无需重新配对。迁移到 1.9.3 时请按[旧版迁移步骤](docs/security.md#repair-pin)操作。

## 1.9.1

- 规则和元数据按数据解析，限制配置包成员与恢复范围。默认导出隐藏凭据。
- 安装更新固定版本及 SHA256。Webhook 支持本地锁定，通知目标默认限制为公网 HTTPS。
- systemd 服务改用专用账户，定时任务集中加锁，SSH 连接忽略本机配置文件。

首次升级请阅读[安全安装与迁移](docs/security.md)，特别是已有服务、反向代理和发布目标的配置。

## 1.9.0

- 新增 `dog security status`、`lock`、`unlock` 和 `ids`。可从本机暂停 Telegram 收发及设备代理，解锁时清除旧面板。
- 推送和双向管理统一要求 HTTPS，关闭链接预览，启用消息保护。分开限制访客、授权用户和管理员的请求频率。
- 收紧配置和专用密钥权限，限制 SSH 代理请求时长、大小与并发，激活临时密钥时复核有效期。
- 升级前请将 HTTP 推送地址换成可信 HTTPS。`/reset` 和 `/delete` 改为按钮确认，文字 `CONFIRM` 不再直接执行。

[安全防护与紧急锁定](docs/port-traffic-dog-README.md#security)

## 1.8.0

- 新增 `dog upgrade`。管理员可用 `/update` 升级主控机，或用 `/update hk` 升级指定设备。`/version` 显示版本与最近一次后台任务的状态。
- 在 Telegram 中首次安装 Realm、管理服务和编辑普通转发规则。更换监听端口、目标或协议时保留备注和启停状态，应用失败时尝试恢复原配置。
- 首页新增可直接复制到 BotFather 的命令菜单。点击添加节点、查询端口、配额等命令时会打开对应的输入面板。
- 从旧版首次升级，请先在主控机和各被管机执行一次 `dog update --dog-only`。原有管理员会获得上述维护权限。

[安装与更新](docs/port-traffic-dog-README.md#upgrade) · [Realm 命令](docs/port-traffic-dog-README.md#realm-control)

## 1.7.0

- 管理员可从 Telegram「添加设备」或 `/adddevice` 发起接入。支持新服务器一条命令安装配对，也可使用已有 SSH 授权直接添加。
- 自动生成每台设备独立的 Ed25519 密钥。主控通过配对码固定主机公钥，目标机仅授权流量狗代理。未完成配对时，临时授权 5 分钟后失效。
- 移除自动接入设备时尝试撤销对应公钥。配置导出排除设备私钥和登记表，导入保留本机设备。

[一键接入与撤销授权](docs/port-traffic-dog-README.md#devices)

## 1.6.0

- 新增 Telegram 多设备管理。管理员通过 `/devices` 在已登记的服务器间切换，查看流量并管理节点。只有主控机轮询机器人。
- 新增 `/realm` 和 `/realm 设备名`，支持服务启停、重启和普通中转规则增删、暂停与启用。
- 设备操作绑定具体机器，确认时复核配置。原有私聊命令仍针对主控机。安装器补齐 SSH 客户端，升级保留设备登记。

[设备接入与 Realm 操作](docs/port-traffic-dog-README.md#devices)

## 1.5.0

- 新增全新服务器安装和 `dog update` 更新命令，统一从 MavisTok 的 GitHub 仓库拉取完整程序。
- 自动检测 233boy 和 sing-box，首次安装时使用空入站配置。支持 `--dog-only` 单独安装流量监控。
- 兼容尚无端口的监控快照。使用稳定的定时任务入口，更新时备份配置并保留原节点、用量和用户授权。
- 修复 Debian 自带 jq 1.6 无法解析 Telegram 列表按钮的问题。

[安装与更新](docs/port-traffic-dog-README.md#upgrade)

## 1.4.4-tg.5+local1

### 节点管理

- 服务器菜单新增「8. sing-box 节点管理」，Telegram 新增 `/nodes`。列表显示监听、暂停及监控状态。
- 调用本机 233boy 脚本生成节点配置，支持 12 种协议与传输组合。新增节点默认监听 `::`，自动关联监控。凭据在服务器上查看。
- 暂停会保留配置和用户授权，恢复沿用原凭据。删除节点会撤销用户授权，保留统计、配额和监控限制。
- 修改端口时保留计数器和已用配额，同步更新重置任务、限速与授权。

### 权限与升级

- 管理员在私聊中确认节点操作。普通用户可以查询获授权端口，另获授权后可自助更换端口。
- 启用变更前检查候选配置，重启后检查监听状态。发生常规错误时尝试回滚。
- 面向现有托管安装。主脚本、通知模块和维护脚本需要一并更新。请在升级前备份并核对管理员权限。

[查看升级步骤与命令](docs/port-traffic-dog-README.md#upgrade)
