#!/bin/bash
# 推送和管理共用相同的出口策略。禁止 URL 内嵌账号、参数、片段或新的 curl 配置行。
DOG_OUTBOUND="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/outbound.py"
dog_destination() {
    local -a flags=()
    if [[ -d $CONFIG_DIR/.allow-private-proxy && ! -L $CONFIG_DIR/.allow-private-proxy ]]; then
        flags+=(--allow-private-proxy)
    fi
    (( ${#2} <= 8192 )) || return 1
    python3 -I -B "$DOG_OUTBOUND" "$1" "${flags[@]}" <<< "$2"
}

tg_https_host() { dog_destination telegram "$1" >/dev/null; }

tg_http() {
    local host=$1 token=$2 method=$3 timeout=$4 option value config response
    shift 4
    [[ ! -e $CONFIG_DIR/.remote-locked && ! -L $CONFIG_DIR/.remote-locked ]] || return 1
    local connect
    connect=$(dog_destination telegram "$host") || return 1
    [[ $token =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || return 1
    case $method in
    sendMessage)
        # Internal marker, never sent to Telegram. All other messages stay protected.
        if [[ ${1:-} == --join-block ]]; then
            shift
            set -- "$@" -d parse_mode=HTML
        else
            set -- "$@" -d protect_content=true
        fi
        set -- "$@" -d 'link_preview_options={"is_disabled":true}'
        ;;
    editMessageText) set -- "$@" -d 'link_preview_options={"is_disabled":true}' ;;
    getUpdates | answerCallbackQuery) ;;
    *) return 1 ;;
    esac
    # curl 从标准输入读 URL 和表单，避免 Token、消息和按钮内容进入进程参数。
    config="url = \"${host%/}/bot$token/$method\""
    while (( $# )); do
        [[ $# -ge 2 && $2 =~ ^[a-z_]+= ]] || return 1
        case $1 in
            -d|--data-urlencode) option=data-urlencode ;;
            *) return 1 ;;
        esac
        value=${2//\\/\\\\}
        value=${value//\"/\\\"}
        value=${value//$'\n'/\\n}
        value=${value//$'\r'/\\r}
        config+=$'\n'"$option = \"$value\""
        shift 2
    done
    # 旧版 curl 对未知长度的响应不能仅靠 --max-filesize 限制。
    response=$(set -o pipefail
        curl -q -fs --globoff --noproxy '*' --connect-to "$connect" --proto-redir '=https' --proto '=https' --tlsv1.2 --connect-timeout 5 --max-time "$timeout" \
            --max-filesize 2097152 --config - <<< "$config" | head -c 2097153
    ) || return 1
    local LC_ALL=C
    (( ${#response} <= 2097152 )) || return 1
    printf '%s\n' "$response"
}
