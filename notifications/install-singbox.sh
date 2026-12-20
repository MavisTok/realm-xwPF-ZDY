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
    curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 12 --max-time 180 "$1" -o "$2"
    printf '%s  %s\n' "$3" "$2" | sha256sum --check --status || die '下载文件校验失败，已中止'
}
[[ $EUID == 0 ]] || die '需要 root'
exec 7>/run/port-traffic-dog-singbox.lock
flock -w 60 7 || die '等待安装锁超时'
if [[ -x $sb/bin/sing-box && -s $sb/config.json && -d $sb/conf && -s $sb/sh/sing-box.sh && -s $sb/sh/src/core.sh && -s $sb/sh/src/init.sh ]]; then
    echo '已检测到 233boy，保留现有配置和服务状态。'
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
    chmod 700 "$work/new/bin/sing-box"
    echo '{"log":{"level":"info"},"dns":{},"outbounds":[{"type":"direct","tag":"direct"}]}' > "$work/new/config.json"
    "$work/new/bin/sing-box" check -c "$work/new/config.json" -C "$work/new/conf"
    cat > "$work/service" <<EOF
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
