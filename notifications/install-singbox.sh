#!/usr/bin/env bash
# 只安装缺失的 233boy 管理脚本和 sing-box，不调用会额外创建节点的上游安装入口。
set -euo pipefail
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
sb=/etc/sing-box
unit=/etc/systemd/system/sing-box.service
rev=6082f1bf70ed4550a5fbd5c9fe147ba5228189d5
version=1.14.10
die() { echo "233boy：$*" >&2; exit 1; }
fetch() {
    curl -q -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 2 --connect-timeout 12 --max-time 180 "$1" -o "$2"
    printf '%s  %s\n' "$3" "$2" | sha256sum --check --status || die '下载文件校验失败，已中止'
}
ensure_account() {
    if ! id sing-box >/dev/null 2>&1; then
        useradd --system --user-group --no-create-home --shell /usr/sbin/nologin sing-box
    fi
    [[ $(id -u sing-box) != 0 && $(id -gn sing-box) == sing-box &&
       $(getent passwd sing-box | cut -d: -f7) =~ /(nologin|false)$ ]] || die '请检查 sing-box 系统账户'
}
render_service() {
    cat > "$1" <<EOF
[Unit]
Description=sing-box (233boy)
After=network.target nss-lookup.target
[Service]
ExecStart=$sb/bin/sing-box run -c $sb/config.json -C $sb/conf
Restart=on-failure
RestartPreventExitStatus=23
User=sing-box
Group=sing-box
LimitNOFILE=1048576
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
InaccessiblePaths=-/etc/port-traffic-dog
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=true
LockPersonality=true
SystemCallFilter=@system-service
UMask=0077
ReadOnlyPaths=/etc/sing-box
[Install]
WantedBy=multi-user.target
EOF
}

# Explicit opt-in only. Refuse custom units, drop-ins, non-regular files and foreign owners.
harden_existing() {
    local path backup running=false
    [[ -f $unit && ! -L $unit && $(systemctl show sing-box -p FragmentPath --value) == "$unit" &&
       -z $(systemctl show sing-box -p DropInPaths --value) ]] || die '请检查自定义服务'
    cmp -s "$unit" - <<EOF || die '仅支持迁移流量狗 1.9.0 原版服务'
[Unit]
Description=sing-box (233boy)
After=network.target nss-lookup.target
[Service]
ExecStart=$sb/bin/sing-box run -c $sb/config.json -C $sb/conf
Restart=on-failure
RestartPreventExitStatus=23
NoNewPrivileges=true
LimitNOFILE=1048576
PrivateTmp=true
ProtectSystem=full
[Install]
WantedBy=multi-user.target
EOF
    local -a dirs=("$sb" "$sb/bin" "$sb/conf") files=("$sb/config.json")
    shopt -s nullglob
    files+=("$sb"/conf/*.json)
    for path in "${dirs[@]}"; do
        [[ -d $path && ! -L $path && -O $path ]] || die "目录异常 $path"
    done
    for path in "${files[@]}" "$sb/bin/sing-box"; do
        [[ -f $path && ! -L $path && -O $path && $(stat -c '%h' "$path") == 1 ]] || die "文件异常 $path"
    done
    systemctl is-active --quiet sing-box && running=true
    ensure_account
    backup=$(mktemp -d /etc/.sing-box-before-hardening.XXXXXXXX)
    cp -p "$unit" "$backup/previous"
    echo "原服务文件备份在 $backup/previous"
    chown root:sing-box "${dirs[@]}" "${files[@]}" "$sb/bin/sing-box"
    chmod 750 "${dirs[@]}" "$sb/bin/sing-box"
    chmod 640 "${files[@]}"
    runuser -u sing-box -- "$sb/bin/sing-box" check -c "$sb/config.json" -C "$sb/conf"
    render_service "$backup/service"
    install -m 644 "$backup/service" "$unit"
    systemctl daemon-reload
    if [[ $running == true ]] && ! { systemctl restart sing-box && sleep 2 && systemctl is-active --quiet sing-box; }; then
        cp -p "$backup/previous" "$unit"
        systemctl daemon-reload
        systemctl restart sing-box
        die '启动检查失败，已恢复原服务定义，请检查日志和外部证书权限。'
    fi
}

[[ $EUID == 0 ]] || die '需要 root'
exec 7>/run/port-traffic-dog-singbox.lock
flock -w 60 7 || die '等待安装锁超时'
if [[ ${1:-} == --harden-existing ]]; then
    harden_existing
    exit 0
fi
if [[ -x $sb/bin/sing-box && -s $sb/config.json && -d $sb/conf && -s $sb/sh/sing-box.sh && -s $sb/sh/src/core.sh && -s $sb/sh/src/init.sh ]]; then
    echo '已检测到 233boy，保留现有配置和服务状态。'
    if [[ $(systemctl show sing-box.service -p User --value) != sing-box ]]; then
        echo '现有服务尚未切换到专用账户，请按升级说明迁移。' >&2
    fi
    exit 0
fi
repair=false
if [[ -e $sb || -L $sb ]] || systemctl cat sing-box.service >/dev/null 2>&1 || command -v sing-box >/dev/null; then
    # 仅当目录、内核、服务启动路径均吻合时补回 sh/，不接管发行版或自定义服务。
    [[ ! -L $sb && -x $sb/bin/sing-box && -s $sb/config.json && -d $sb/conf && ! -e $sb/sh && ! -L $sb/sh ]] &&
        systemctl cat sing-box.service | grep -F "ExecStart=$sb/bin/sing-box run -c $sb/config.json -C $sb/conf" >/dev/null ||
        die '发现其他或不完整的 sing-box 安装，未覆盖。请先核对 /etc/sing-box 和服务配置。'
    repair=true
fi
for name in sb sing-box; do
    dest=/usr/local/bin/$name
    if [[ -e $dest || -L $dest ]]; then
        [[ $(readlink "$dest" || :) == "$sb/sh/sing-box.sh" ]] || die "$dest 已被占用"
    fi
done
work=$(mktemp -d /etc/.dog-singbox.XXXXXXXX)
fresh=false
cleanup() {
    if [[ $fresh == true ]]; then
        systemctl disable --now sing-box.service >/dev/null 2>&1 || true
        rm -f "$unit"
        mv -T "$sb" "$work/new" || true
        systemctl daemon-reload || true
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
echo '从 233boy/sing-box 下载并校验管理脚本…'
mkdir -p "$work/new/sh"
fetch "https://codeload.github.com/233boy/sing-box/tar.gz/$rev" "$work/sh.tgz" \
    d18322f3aceaa8181d0cc898f7f5b6712de228885d68b4288d653b34c63b3905
tar -xzf "$work/sh.tgz" -C "$work/new/sh" --strip-components=1 --no-same-owner \
    "sing-box-$rev/sing-box.sh" "sing-box-$rev/src" "sing-box-$rev/LICENSE"
chmod 700 "$work/new/sh/sing-box.sh"
if [[ $repair == true ]]; then
    mv -T "$work/new/sh" "$sb/sh"
else
    case $(uname -m) in
        x86_64) arch=amd64; digest=24a403542634e41096e485a3ecf771a536a809450d31fe1794d41eba38ea4182 ;;
        aarch64) arch=arm64; digest=a7d6e6d3a77e572735994a3dda96a48f60b454463d2b03a6fa65bf783e3726a1 ;;
        *) die '内核自动安装支持 amd64 / arm64' ;;
    esac
    echo "下载并校验 sing-box $version ($arch)…"
    pkg=sing-box-$version-linux-$arch-musl
    fetch "https://github.com/SagerNet/sing-box/releases/download/v$version/$pkg.tar.gz" "$work/core.tgz" "$digest"
    mkdir "$work/new/bin" "$work/new/conf"
    tar -xzf "$work/core.tgz" -C "$work/new/bin" --strip-components=1 --no-same-owner "$pkg/sing-box"
    ensure_account
    chown root:sing-box "$work/new" "$work/new/bin" "$work/new/bin/sing-box" "$work/new/conf"
    chmod 750 "$work/new" "$work/new/bin" "$work/new/bin/sing-box" "$work/new/conf"
    echo '{"log":{"level":"info"},"dns":{},"outbounds":[{"type":"direct","tag":"direct"}]}' > "$work/new/config.json"
    chown root:sing-box "$work/new/config.json"
    chmod 640 "$work/new/config.json"
    "$work/new/bin/sing-box" check -c "$work/new/config.json" -C "$work/new/conf"
    render_service "$work/service"
    [[ ! -e $unit && ! -L $unit && ! -e $sb ]] || die '安装目标已变化'
    mkdir -p /var/log/sing-box
    mv -T "$work/new" "$sb"
    fresh=true
    install -m 644 "$work/service" "$unit"
    systemctl daemon-reload
    systemctl enable --now sing-box.service
    sleep 1
    systemctl is-active --quiet sing-box.service
    fresh=false
fi
for name in sb sing-box; do
    [[ -L /usr/local/bin/$name ]] || ln -s "$sb/sh/sing-box.sh" "/usr/local/bin/$name"
done
echo '233boy 已就绪。用 dog 菜单 8 添加节点。'
