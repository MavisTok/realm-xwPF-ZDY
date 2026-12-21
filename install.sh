#!/usr/bin/env bash
# 端口流量狗安装器。在线安装和 dog update 都使用同一次下载中的完整代码。
set -euo pipefail
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
base=/opt/port-traffic-dog
config=/etc/port-traffic-dog
entry=/usr/local/bin/dog
repo=https://codeload.github.com/MavisTok/realm-xwPF-ZDY/tar.gz/refs/heads/main
work=''
stage=''
die() { echo "安装失败：$*" >&2; exit 1; }
cleanup() {
    if [[ -n $work ]]; then rm -rf -- "$work"; fi
    if [[ -n $stage ]]; then rm -rf -- "$stage"; fi
}

install_dependencies() {
    local missing=() tool package
    for tool in curl tar gzip sha256sum flock python3 jq nft tc ss ip bc awk unzip cron crontab wget openssl pgrep ssh ssh-keygen systemd-run; do
        command -v "$tool" >/dev/null && continue
        case "$tool" in
            tc|ss|ip) package=iproute2 ;;
            cron|crontab) package=cron ;;
            awk) package=gawk ;;
            nft) package=nftables ;;
            flock) package=util-linux ;;
            pgrep) package=procps ;;
            systemd-run) package=systemd ;;
            ssh|ssh-keygen) package=openssh-client ;;
            sha256sum) package=coreutils ;;
            *) package=$tool ;;
        esac
        missing+=("$package")
    done
    [[ -s /etc/ssl/certs/ca-certificates.crt ]] || missing+=(ca-certificates)
    [[ -f /usr/share/zoneinfo/Asia/Shanghai ]] || missing+=(tzdata)
    if (( ${#missing[@]} )); then
        apt-get update -qq
        apt-get install -y --no-install-recommends "${missing[@]}"
    fi
    python3 -I -c 'from zoneinfo import ZoneInfo; ZoneInfo("Asia/Shanghai")' || die '需要 Python 3.9+ 和 tzdata'
    systemctl enable --now cron
}

download() {
    work=$(mktemp -d)
    echo '从 MavisTok/realm-xwPF-ZDY 的 main 分支下载端口流量狗…'
    curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 12 --max-time 120 \
        "$repo" -o "$work/main.tgz"
    local prefix=realm-xwPF-ZDY-main
    tar -xzf "$work/main.tgz" --no-same-owner -C "$work" --strip-components=1 \
        "$prefix/install.sh" "$prefix/port-traffic-dog.sh" "$prefix/notifications"
    [[ -f $work/install.sh && ! -L $work/install.sh ]] || die '下载包不完整'
    bash -n "$work/install.sh"
    bash "$work/install.sh" --local "$@"
}

deploy() {
    local src file backup old='' command_path
    src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
    for file in "$base" "$base/releases" "$base/backups" "$config" "$config/config.json" "$config/devices.json"; do
        [[ ! -L $file && ( ! -e $file || -O $file ) ]] || die "拒绝使用链接或非 root 所有的路径 $file"
    done
    install -d -m 700 "$base" "$base/releases" "$base/backups"
    mkdir -p /usr/local/bin
    exec 8>"$base/.install.lock"
    flock -n 8 || die '另一个安装任务正在运行'
    [[ ! -e $base/current || -L $base/current ]] || die "$base/current 不是安装器管理的链接"
    if [[ -L $base/current ]]; then old=$(readlink "$base/current"); fi
    if [[ -e $entry || -L $entry ]]; then
        [[ $(readlink "$entry" || :) == "$base/current/port-traffic-dog.sh" ]] ||
            { [[ -f $entry ]] && grep -q 'port-traffic-dog\|端口流量狗' "$entry"; } ||
            die "$entry 已被其他程序占用，未覆盖"
    fi
    if [[ -e $config/config.json ]]; then
        jq -e '(.ports|type)=="object" and .nftables.family=="inet" and .nftables.table_name=="port_traffic_monitor"' \
            "$config/config.json" >/dev/null || die '已有配置损坏或监控表不兼容，未覆盖'
    fi
    stage=$(mktemp -d "$base/releases/dog.XXXXXXXX")
    mkdir "$stage/notifications"
    for file in install.sh port-traffic-dog.sh notifications/{install-singbox,telegram,telegram-http,telegram-control,telegram-menu,telegram-node,telegram-users,webhook}.sh notifications/{maintenance,singbox_node,device,realm_control,pairing,upgrade,telegram_guard}.py; do
        [[ -s $src/$file && ! -L $src/$file ]] || die "缺少模块 $file"
        install -m 700 "$src/$file" "$stage/$file"
        case $file in
            *.sh) bash -n "$stage/$file" ;;
            *.py) python3 -I -c 'import sys; compile(open(sys.argv[1],"rb").read(),sys.argv[1],"exec")' "$stage/$file" ;;
        esac
    done
    "$stage/port-traffic-dog.sh" --check-deps
    "$stage/port-traffic-dog.sh" --version
    backup=$(mktemp -d "$base/backups/$(date +%Y%m%d-%H%M%S).XXXXXX")
    if [[ -f $config/config.json ]]; then cp -p "$config/config.json" "$backup/"; fi
    if [[ -f $config/devices.json ]]; then cp -p "$config/devices.json" "$backup/"; fi
    if [[ -e $entry || -L $entry ]]; then cp -a "$entry" "$backup/dog"; fi
    if ! LC_ALL=C crontab -l > "$backup/crontab" 2>"$backup/cron.err"; then
        grep -q '^no crontab for ' "$backup/cron.err" || die '读取 root crontab 失败'
    fi
    printf '%s\n' "$old" > "$backup/previous"
    # 完成配置和内核检查后才切换入口。旧版本保留供回退，运行中的进程仍从原目录加载模块。
    "$stage/port-traffic-dog.sh" --initialize
    work=$(mktemp -d "$base/.switch.XXXXXXXX")
    ln -s "$stage" "$work/current"
    mv -Tf "$work/current" "$base/current"
    stage=''
    command_path=$(mktemp -d /usr/local/bin/.dog.XXXXXXXX)
    ln -s "$base/current/port-traffic-dog.sh" "$command_path/dog"
    mv -Tf "$command_path/dog" "$entry"
    rmdir "$command_path"
    echo "端口流量狗已就绪。运行 dog 打开菜单，运行 dog update 更新。备份位于 $backup"
    if [[ ${1:-} != --dog-only ]]; then
        bash "$base/current/notifications/install-singbox.sh" || {
            echo '流量狗安装成功。233boy 未就绪，排查后可运行 dog --install-233boy 重试。' >&2
            return 2
        }
    fi
}

main() {
    trap cleanup EXIT
    [[ $EUID == 0 ]] || die '请用 root 或 sudo bash 运行'
    [[ -f /etc/debian_version && -d /run/systemd/system ]] || die '需要使用 systemd 的 Debian 或 Ubuntu'
    local local_install=false
    if [[ ${1:-} == --local ]]; then local_install=true; shift; fi
    if [[ ${1:-} == --join ]]; then
        [[ $# == 3 && $2 =~ ^[0-9]{10}$ && $3 =~ ^AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}$ ]] ||
            die '接入参数无效，请在 Telegram 中重新生成命令'
        local now
        now=$(date +%s)
        (( 10#$2 > now && 10#$2 <= now + 330 )) || die '接入命令已过期，请校时并重新添加设备'
    else
        [[ $# == 0 || ( $# == 1 && $1 == --dog-only ) ]] || die '用法：bash install.sh [--local] [--dog-only | --join 截止时间 公钥]'
    fi
    if [[ $local_install == true ]]; then
        install_dependencies
        deploy "$@"
        if [[ ${1:-} == --join ]]; then
            "$entry" device join "$2" "$3"
        fi
    else
        if ! command -v curl >/dev/null || [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
            apt-get update -qq
            apt-get install -y ca-certificates curl
        fi
        download "$@"
    fi
}

main "$@"
