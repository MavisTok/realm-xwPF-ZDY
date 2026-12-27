#!/usr/bin/env bash
# 端口流量狗安装器。在线安装和 dog update 都使用同一次下载中的完整代码。
set -euo pipefail
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
base=/opt/port-traffic-dog
config=/etc/port-traffic-dog
entry=/usr/local/bin/dog
repo=https://github.com/MavisTok/realm-xwPF-ZDY/releases/download
tag=''
digest=''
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
    [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ && $digest =~ ^[0-9a-f]{64}$ ]] ||
        die '请指定可信版本和 SHA256，或在已验证的发布包中使用 --local'
    work=$(mktemp -d)
    curl -q -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 2 --connect-timeout 12 --max-time 120 \
        "$repo/$tag/port-traffic-dog.tar.gz" -o "$work/dog.tgz"
    (cd "$work" && printf '%s  dog.tgz\n' "$digest" | sha256sum -c - >/dev/null) ||
        die '发布包 SHA256 校验失败'
    tar -xzf "$work/dog.tgz" --no-same-owner --no-same-permissions -C "$work"
    [[ -f $work/install.sh && ! -L $work/install.sh ]] || die '下载包不完整'
    printf '%s %s\n' "$tag" "$digest" > "$work/release.pin"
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
    mkdir "$stage/notifications" "$stage/lib"
    if [[ -f $src/release.pin && ! -L $src/release.pin ]]; then
        local release_tag release_digest
        read -r release_tag release_digest <"$src/release.pin" || die '无法读取安装包发布目标'
        [[ $release_tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ && $release_digest =~ ^[0-9a-f]{64}$ ]] &&
            printf '%s %s\n' "$release_tag" "$release_digest" | cmp -s - "$src/release.pin" || die '安装包发布目标无效'
        grep -Fxq "readonly SCRIPT_VERSION=\"${release_tag#v}\"" "$src/port-traffic-dog.sh" || die '安装包版本与发布目标不一致'
        [[ ! -L $config/release.pin && ( ! -e $config/release.pin || -f $config/release.pin ) ]] || die '发布记录路径异常'
        install -m 600 -o root -g root "$src/release.pin" "$stage/release.pin"
    fi
    for file in install.sh port-traffic-dog.sh xwPF.sh xwFailover.sh xw_realm_OCR.sh speedtest.sh lib/{core,realm,rules,server,ui}.sh lib/safe_config.py notifications/{install-singbox,telegram,telegram-http,telegram-control,telegram-menu,telegram-node,telegram-users,webhook}.sh notifications/{outbound,maintenance,singbox_node,device,realm_control,pairing,upgrade,telegram_guard}.py; do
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
    if [[ -f $config/release.pin && ! -L $config/release.pin ]]; then cp -p "$config/release.pin" "$backup/"; fi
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
    if [[ -f $base/current/release.pin ]]; then
        local record
        record=$(mktemp "$config/.pin.XXXXXXXX")
        if ! install -m 600 -o root -g root "$base/current/release.pin" "$record" || ! mv -Tf "$record" "$config/release.pin"; then
            rm -f -- "$record"
            die '程序已切换，但发布记录同步失败'
        fi
    fi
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
    if [[ $local_install == false ]]; then
        if [[ ${1:-} == --release && $# -ge 3 ]]; then
            tag=$2 digest=$3
            shift 3
        else
            [[ -f $config/release.pin && ! -L $config/release.pin && $(stat -c '%u:%g:%a' "$config/release.pin") == 0:0:600 ]] ||
                die '缺少可信发布目标，请先设置 /etc/port-traffic-dog/release.pin (root:root 0600)'
            read -r tag digest < "$config/release.pin" || die '无法读取发布目标'
            printf '%s %s\n' "$tag" "$digest" | cmp -s - "$config/release.pin" || die '发布目标必须为单行版本号和摘要'
        fi
    fi
    if [[ ${1:-} == --join ]]; then
        [[ $# == 3 && $2 =~ ^[0-9]{10}$ && $3 =~ ^AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}$ ]] ||
            die '接入参数无效，请在 Telegram 中重新生成命令'
        local now
        now=$(date +%s)
        (( 10#$2 > now && 10#$2 <= now + 330 )) || die '接入命令已过期，请校时并重新添加设备'
    else
        [[ $# == 0 || ( $# == 1 && $1 == --dog-only ) ]] || die '用法：bash install.sh [--local | --release vX.Y.Z SHA256] [--dog-only | --join 截止时间 公钥]'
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
