#!/bin/bash
# 推送和管理共用相同的出口策略。禁止 URL 内嵌账号、参数、片段或新的 curl 配置行。
tg_https_host() {
    local pattern='^https://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:([1-9][0-9]{0,4}))?(/[A-Za-z0-9._/-]*)?$'
    [[ $1 =~ $pattern ]] && (( ${BASH_REMATCH[3]:-0} <= 65535 ))
}

tg_http() {
    local host=$1 token=$2 method=$3 timeout=$4 option value config response
    shift 4
    [[ ! -e $CONFIG_DIR/.remote-locked && ! -L $CONFIG_DIR/.remote-locked ]] || return 1
    tg_https_host "$host" && [[ $token =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || return 1
    case $method in
        sendMessage) set -- "$@" -d protect_content=true -d 'link_preview_options={"is_disabled":true}' ;;
        editMessageText) set -- "$@" -d 'link_preview_options={"is_disabled":true}' ;;
        getUpdates|answerCallbackQuery) ;;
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
        curl -q -fs --proto '=https' --tlsv1.2 --connect-timeout 5 --max-time "$timeout" \
            --max-filesize 2097152 --config - <<< "$config" | head -c 2097153
    ) || return 1
    local LC_ALL=C
    (( ${#response} <= 2097152 )) || return 1
    printf '%s\n' "$response"
}
