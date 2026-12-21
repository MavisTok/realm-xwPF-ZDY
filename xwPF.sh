#!/bin/bash

# xwPF - Realm 端口转发管理工具
# Bootstrap 引导器 + 入口

# 安装路径
INSTALL_DIR="/usr/local/bin"
LIB_DIR="$INSTALL_DIR/lib"
SHORTCUT_PATH="/usr/local/bin/pf"

# 模块列表（加载顺序）
LIB_FILES=("core.sh" "rules.sh" "server.sh" "realm.sh" "ui.sh")

# 颜色
_RED='\033[0;31m'
_GREEN='\033[0;32m'
_YELLOW='\033[1;33m'
_BLUE='\033[0;34m'
_NC='\033[0m'

# Never mix a running release with scripts fetched from a branch.
_bootstrap() {
    local src f
    src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P) || return 1
    for f in xwPF.sh lib/{core,rules,server,realm,ui}.sh lib/safe_config.py xwFailover.sh xw_realm_OCR.sh speedtest.sh; do
        [[ -s $src/$f && ! -L $src/$f ]] || { echo "缺少发布文件 $f"; return 1; }
        if [[ $f == *.sh ]]; then bash -n "$src/$f" || return 1; fi
    done
    [[ ! -L $LIB_DIR && ! -L /etc/realm ]] || return 1
    mkdir -p "$LIB_DIR" /etc/realm || return 1
    for f in xwPF.sh lib/{core,rules,server,realm,ui}.sh lib/safe_config.py; do
        install -m 755 "$src/$f" "$INSTALL_DIR/$f" || return 1
    done
    for f in xwFailover.sh xw_realm_OCR.sh speedtest.sh; do
        install -m 700 "$src/$f" "/etc/realm/$f" || return 1
    done
    ln -sf "$INSTALL_DIR/xwPF.sh" "$SHORTCUT_PATH" || return 1
    if [[ -e /etc/realm/health/health_check.sh ]]; then
        bash /etc/realm/xwFailover.sh refresh || return 1
    fi
}

# 加载模块
_load_libs() {
    if [ ! -d "$LIB_DIR" ] || [ ! -f "$LIB_DIR/core.sh" ]; then
        echo -e "${_RED}错误: 未找到模块目录，请先安装${_NC}"
        return 1
    fi

    for f in "${LIB_FILES[@]}"; do
        if [ -f "$LIB_DIR/$f" ]; then
            # shellcheck disable=SC1090 # Fixed LIB_FILES list above.
            source "$LIB_DIR/$f" || return 1
        else
            echo -e "${_RED}错误: 缺少模块 $f${_NC}"
            return 1
        fi
    done
}

# 主入口
case "${1:-}" in
    install)
        [ "$(id -u)" -ne 0 ] && { echo -e "${_RED}错误: 需要 root 权限${_NC}"; exit 1; }
        _bootstrap || exit 1
        _load_libs || exit 1
        smart_install || exit 1
        ;;
    *)
        _load_libs || exit 1
        main "$@"
        ;;
esac
