#!/bin/bash
# shellcheck source=notifications/telegram-http.sh
source "$(dirname "${BASH_SOURCE[0]}")/telegram-http.sh"
# 由 port-traffic-dog.sh 加载；与定时推送独立，只接受指定用户的私聊。
# shellcheck source=notifications/telegram-menu.sh
source "$(dirname "${BASH_SOURCE[0]}")/telegram-menu.sh"
# shellcheck source=notifications/telegram-users.sh
source "$(dirname "${BASH_SOURCE[0]}")/telegram-users.sh"
# shellcheck source=notifications/telegram-node.sh
source "$(dirname "${BASH_SOURCE[0]}")/telegram-node.sh"

tg_api() {
    local method=$1
    shift
    tg_http "$tg_host" "$tg_token" "$method" 30 "$@"
}

tg_credentials() {
    # 同一次读取取得 Token 和地址，避免配置切换时把旧凭据发到新地址。
    IFS=$'\t' read -r tg_token tg_host < <(jq -er '.notifications.telegram |
        [.bot_token, (.api_host // "https://api.telegram.org")] | @tsv' "$CONFIG_FILE") || return 1
    tg_host=${tg_host%/}
    [[ $tg_token =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] && tg_https_host "$tg_host"
}

tg_configure_control() {
    local tg_token tg_host admin choice response offset tmp
    admin=$(jq -r '.notifications.telegram.control.admin_id // "未开启"' "$CONFIG_FILE") || return 1
    echo "Telegram 双向管理 | 私聊管理员: $admin"
    echo '1. 授权/更换管理员并开启  2. 关闭  0. 返回'
    echo '注意：重新授权或关闭会清除全部只读用户授权。'
    read -r -p '请选择: ' choice
    case $choice in
        2) disable_telegram_control || return 1; echo '已关闭双向管理，不影响定时推送。'; return 0 ;;
        1) ;;
        *) return 0 ;;
    esac
    if [[ -e $CONFIG_DIR/.remote-locked ]]; then
        echo '远程管理已锁定。请先检查 dog security status，解锁后再授权。'
        return 1
    fi
    if ! tg_credentials; then
        echo '请先配置 Telegram Bot 和受信任的 HTTPS API Host。'
        return 1
    fi
    echo "API: $tg_host。该服务能读取 Token 并代发管理命令，请仅使用可信服务。"
    echo '请使用独立机器人，不能与其他 getUpdates 或 Webhook 共用；开启时会跳过积压消息。'
    read -r -p '管理员个人 Telegram 数字 ID（非群号）: ' admin
    [[ $admin =~ ^[1-9][0-9]{0,15}$ ]] || { echo '无效的个人 ID。'; return 1; }
    read -r -p "确认授权 $admin 管理本机和已登记设备、Realm 及 sing-box 节点（含安装、升级、删除、重启）？[y/N] " choice
    [[ $choice == [Yy] ]] || return 0
    # 和正在运行的轮询互斥；先撤销旧授权，等待长轮询退出。
    disable_telegram_control || return 1
    (
        flock -w 35 8 || return 1
        response=$(tg_api getUpdates -d offset=-1 -d limit=1 -d timeout=0 -d 'allowed_updates=["message","callback_query"]') || return 1
        offset=$(jq -er 'select(.ok == true) | ((.result[-1].update_id // -1) + 1)' <<< "$response") || {
            echo '无法获取消息，请检查 Token 和 Webhook / getUpdates 冲突。'; return 1;
        }
        update_config --arg id "$admin" --argjson offset "$offset" --argjson now "$(date +%s)" '
            .notifications.telegram.control = {enabled:true, admin_id:$id, offset:$offset, since:$now}' || return 1
        tmp=$(mktemp) || return 1
        crontab -l > "$tmp" 2>/dev/null || { rm -f "$tmp"; return 1; }
        printf '* * * * * %q --telegram-poll >/dev/null 2>&1  # 端口流量狗Telegram管理\n' "$CRON_SCRIPT" >> "$tmp"
        crontab "$tmp" || { rm -f "$tmp"; return 1; }
        rm -f "$tmp"
        echo '已开启。下一分钟起可私聊机器人发送 /start 打开管理面板。'
    ) 8>"$CONFIG_DIR/.telegram.lock" || { disable_telegram_control; return 1; }
}

tg_help() {
    cat <<'HELP'
端口流量狗 · 私聊管理
/menu — 打开管理面板（/cancel 取消输入）
/users — 用户管理（让对方私聊 /id 获取数字 ID）
/devices — 多设备管理（仅管理员）
/adddevice hk 192.0.2.10 22 — 生成接入命令或用已有 SSH 授权添加
/device hk — 打开已登记的设备
/update、/version — 升级流量狗、查看版本和进度，可加设备名，如 /update hk
/realm — 管理本机转发，远程在 /realm 后加设备名
/realm hk install — 在新设备安装 Realm
/realm hk add 8443 example.org 443 tcp — 添加中转
/realm hk edit 1 9443 example.org 443 — 编辑规则 1
/realm hk pause 1、resume 1、delete 1 — 暂停、启用、删除
/realm hk start、stop、restart — 启动、停止、重启
其余文字命令均操作本机。
/nodes — 节点管理（仅管理员）
/addnode reality 10001 — 新建节点并关联监控
/pause 10001、/resume 10001 — 暂停或恢复节点
/delnode 10001 — 删除节点，保留监控
/node 443 8443 [本机IP] — 预览节点迁移，点确认后执行
/grantmove 123456 443 — 允许已授权用户换端口
/revokemove 123456 443 — 收回修改权限，保留查询
/grant 123456 443 8000-8010 — 增加只读授权
/revoke 123456 443 — 收回指定项，all 收回全部
/status — 整机与端口流量
/list — 监控列表
/port 443 — 详情（00 整机只读）
/add 443 [备注] — 添加双向监控
/remark 443 新备注 — 用 - 清空
/quota 443 100GB — 月配额
/rate 443 20Mbps — 带宽限制
/expiry 443 2030-12-31 — 截止日期
以上三项用 0 取消，可能影响连接。
/reset 443 — 清零流量
/delete 443 — 删除监控和限制
每次一个监控项，也可用 8000-8010 或 80,443。删除和清零按提示确认。
HELP
}

tg_detail() {
    local port=$1 incoming outgoing mode total
    read -r incoming outgoing <<< "$(get_nftables_counter_data "$port")"
    mode=$(jq -r --arg k "$port" '.ports[$k].billing_mode // "double"' "$CONFIG_FILE") || return 1
    total=$(calculate_total_traffic "$incoming" "$outgoing" "$mode")
    printf '%s | 总计 %s | 入站 %s | 出站 %s\n%s\n' "$(get_port_display_name "$port")" \
        "$(format_bytes "$total")" "$(format_bytes "$incoming")" "$(format_bytes "$outgoing")" "$(get_port_status_label "$port")"
}

tg_change_rate() {
    local port=$1 rate=$2 old
    old=$(jq -er --arg k "$port" '.ports[$k].bandwidth_limit.rate // "unlimited"' "$CONFIG_FILE") || return 1
    [ "$old" = unlimited ] || remove_tc_limit "$port" || return 1
    if [ "$rate" = 0 ]; then
        rate=unlimited
    elif ! apply_tc_limit "$port" "$(convert_bandwidth_to_tc "$rate")"; then
        [ "$old" = unlimited ] || apply_tc_limit "$port" "$(convert_bandwidth_to_tc "$old")" || true
        return 1
    fi
    update_config --arg k "$port" --arg rate "$rate" '
        select(.ports[$k]) | .ports[$k].bandwidth_limit = {enabled: ($rate != "unlimited"), rate:$rate}'
}

tg_change_port() {
    local cmd=$1 port=$2 value=$3 key name
    local existing=()
    case $cmd in
        /remark)
            [ "$value" != - ] || value=''
            update_config --arg k "$port" --arg text "$value" 'select(.ports[$k]) | .ports[$k].remark = $text'
            ;;
        /add)
            mapfile -t existing < <(get_monitored_ports)
            check_units_overlap "$port" "${existing[@]}" || return 1
            create_port_config "$port" double 0 "$value" || return 1
            add_nftables_rules "$port" || return 1
            NFT_TABLE_CACHE=''
            name=$(get_counter_name "$(get_counter_key "$port")" out)
            if ! nft_counter_exists "$name" || ! grep -Fq "counter name \"$name\"" <<< "$NFT_TABLE_CACHE"; then
                remove_nftables_rules "$port"
                delete_port_config "$port"
                return 1
            fi
            ;;
        /quota)
            change_port_quota "$port" "$value" || return 1
            NFT_TABLE_CACHE=''
            get_nft_table_dump || return 1
            name=$(get_quota_name "$(get_counter_key "$port")")
            if [ "$value" = 0 ]; then
                ! grep -Fq "quota name \"$name\"" <<< "$NFT_TABLE_CACHE"
            else
                grep -Fq "quota name \"$name\"" <<< "$NFT_TABLE_CACHE"
            fi
            ;;
        /rate) tg_change_rate "$port" "$value" ;;
        /expiry)
            update_config --arg k "$port" --arg date "$value" '
                select(.ports[$k]) | if $date == "0" then del(.ports[$k].expiry)
                else .ports[$k].expiry = {expire_date:$date} end' || return 1
            check_and_apply_expiry "$port" || return 1
            NFT_TABLE_CACHE=''
            get_nft_table_dump || return 1
            name=$(get_expiry_name "$(get_counter_key "$port")")
            if [[ $value == 0 || $value > $(get_beijing_time +%F) ]]; then
                ! grep -Fq "comment \"$name\"" <<< "$NFT_TABLE_CACHE"
            else
                grep -Fq "comment \"$name\"" <<< "$NFT_TABLE_CACHE"
            fi
            ;;
        /reset)
            auto_reset_port "$port" || return 1
            NFT_TABLE_CACHE=''
            save_traffic_data
            ;;
        /delete)
            key=$(get_counter_key "$port") || return 1
            remove_nftables_rules "$port" || return 1
            remove_nftables_quota "$port" || return 1
            remove_expiry_block "$port" || return 1
            NFT_TABLE_CACHE=''
            get_nft_table_dump || return 1
            if grep -Eq "(counter|quota) name \"port_${key}_(in|out|quota)\"|comment \"expiry_block_${key}\"" <<< "$NFT_TABLE_CACHE"; then
                return 1
            fi
            if jq -e --arg k "$port" '.ports[$k].bandwidth_limit.enabled' "$CONFIG_FILE" >/dev/null; then
                remove_tc_limit "$port" || return 1
            fi
            remove_port_auto_reset_cron "$port" || return 1
            delete_port_config "$port" || return 1
            save_traffic_data
            ;;
    esac
}

tg_port_key() {
    [[ $1 =~ ^[0-9]{1,5}(-[0-9]{1,5})?(,[0-9]{1,5}(-[0-9]{1,5})?)*$ ]] || return 1
    normalize_unit_key "$1" 2>/dev/null
}

tg_command() {
    local text=$1 confirmed=${2:-} cmd target value port server
    local ports=()
    read -r cmd target value <<< "$text"
    case $cmd in
        /start|/help) tg_help; return ;;
        /list|/status)
            server=$(jq -r '.notifications.telegram.server_name // ""' "$CONFIG_FILE") || return 1
            printf '%s · %s\n' "${server:-$(hostname)}" "$(get_beijing_time '+%F %T')"
            if [ "$cmd" = /list ]; then
                jq -r '.ports | to_entries[] | "\(.key) · \(.value.name) \(.value.remark // "")"' "$CONFIG_FILE"
            else
                get_nft_table_dump || return 1
                mapfile -t ports < <(get_active_ports)
                for port in "${ports[@]}"; do tg_detail "$port" || return 1; done
            fi
            return ;;
        /port|/add|/remark|/quota|/rate|/expiry|/reset|/delete) ;;
        *) echo '未知命令，发送 /help 查看用法。'; return ;;
    esac
    if [[ $target == "$VPS_PORT_ID" && $cmd == /port ]]; then
        tg_detail "$target"; return
    fi
    if ! port=$(tg_port_key "$target"); then
        echo '端口无效。请使用 1–65535 的端口、端口段或端口组；整机只读。'; return
    fi
    if jq -e --arg k "$port" '.ports[$k]' "$CONFIG_FILE" >/dev/null; then
        if [ "$cmd" = /add ]; then echo "已在监控：$port"; return; fi
    elif [ "$cmd" != /add ]; then
        echo "未找到监控项 $port，请发送 /list 查看完整的监控项。"; return
    fi
    case $cmd in
        /port) get_nft_table_dump && tg_detail "$port"; return ;;
        /add|/remark)
            if [[ ( $cmd == /remark && -z $value ) || ${#value} -gt 96 || $value == *\\* ]]; then
                echo '备注限 96 字，不支持反斜杠。用 /remark 443 - 清空。'; return
            fi ;;
        /quota|/rate)
            if [[ $value != 0 && ! $value =~ ^[1-9][0-9]{0,5}[a-zA-Z]+$ ]] ||
                { [ "$cmd" = /quota ] && ! validate_quota "$value"; } ||
                { [ "$cmd" = /rate ] && ! validate_bandwidth "$value"; }; then
                echo '请使用正整数和单位，例如 /quota 443 100GB 或 /rate 443 20Mbps，0 取消。'; return
            fi ;;
        /expiry) validate_expiry_date "$value" || { echo '请输入有效日期 YYYY-MM-DD 或 0。'; return; } ;;
        /reset|/delete)
            [[ $confirmed == button ]] || { echo '请使用面板按钮确认。'; return; } ;;
    esac
    if [ "$cmd" != /remark ]; then
        get_nft_table_dump || return 1
    fi
    # 与开机恢复和定时规则检查互斥，避免新建过程中触发全表恢复。
    if ! (flock -w 15 9 && tg_change_port "$cmd" "$port" "$value") 9>"$CONFIG_DIR/.restore.lock" >/dev/null; then
        log_notification "Telegram 管理失败 $cmd $port"
        echo "操作失败：$cmd $port。请检查端口重叠、配置及系统规则，部分更改可能已生效。"
        return
    fi
    NFT_TABLE_CACHE=''
    log_notification "Telegram 管理完成 $cmd $port"
    if [ "$cmd" = /delete ]; then echo "已删除监控 $port。"; else echo "已完成 $cmd"; tg_detail "$port"; fi
}

tg_reply() {
    local text=$1 recipient=${2:-$tg_admin} chunk response
    while [ -n "$text" ]; do
        chunk=${text:0:2000}
        text=${text:2000}
        response=$(tg_api sendMessage -d "chat_id=$recipient" --data-urlencode "text=$chunk") || return 1
        jq -e '.ok == true' >/dev/null <<< "$response" || return 1
        if [ -n "$text" ]; then sleep 1; fi
    done
}

# 只接受本人私聊，后续根据发送者 ID 区分管理员与只读用户。
tg_message() {
    jq -er --arg id "$2" --argjson since "$tg_since" '
        .message | select(.chat.type == "private" and .from.is_bot == false
            and (.from.id|tostring) == $id and (.chat.id|tostring) == $id
            and .forward_origin == null and .forward_date == null and .via_bot == null
            and (.date|type) == "number" and .date >= $since and .date >= now - 180 and .date <= now + 30)
        | .text | select(type == "string") | select(length > 0 and length <= 256
            and (test("[\u0000-\u001f\u007f-\u009f]") | not))' <<< "$1"
}

tg_poll() (
    umask 077
    export LC_ALL=C.UTF-8
    local tg_token tg_host tg_admin tg_since offset response update id wait_time
    local deadline=$((SECONDS + 54)) batch guard
    guard="$(dirname "${BASH_SOURCE[0]}")/telegram_guard.py"
    [[ ! -e $CONFIG_DIR/.remote-locked ]] || exit 0
    exec 18>"$CONFIG_DIR/.telegram.lock"
    flock -n 18 || exit 0
    tg_credentials || exit 1
    if [[ -d $CONFIG_DIR/devices.d ]]; then
        python3 -I -B "${SCRIPT_PATH%/*}/notifications/device.py" cleanup || log_notification '临时接入密钥清理失败'
    fi
    # Telegram 闲置一周后可能重新随机分配 update_id。旧消息最多保留一天，
    # 提前释放过期游标，避免新 ID 小于旧游标而收不到命令。
    if jq -e '.notifications.telegram.control | .enabled == true and .offset > 0 and ((.last_update // .since) < now - 172800)' "$CONFIG_FILE" >/dev/null; then
        update_config 'select(.notifications.telegram.control.enabled == true) | .notifications.telegram.control.offset = 0' || exit 1
    fi
    read -r tg_admin tg_since offset < <(jq -er '.notifications.telegram.control | select(.enabled == true)
        | [.admin_id,.since,.offset] | @tsv' "$CONFIG_FILE") || exit 0
    [[ $tg_admin =~ ^[1-9][0-9]{0,15}$ && $tg_since =~ ^[0-9]+$ && $offset =~ ^[0-9]+$ ]] || exit 1
    while (( SECONDS < deadline )) && [[ ! -e $CONFIG_DIR/.remote-locked ]]; do
        wait_time=$((deadline - SECONDS))
        if (( wait_time > 20 )); then wait_time=20; fi
        if ! response=$(tg_api getUpdates -d "offset=$offset" -d "timeout=$wait_time" -d limit=20 -d 'allowed_updates=["message","callback_query"]') ||
            ! batch=$(python3 -I -B "$guard" "$CONFIG_DIR" <<< "$response"); then
            log_notification 'Telegram 轮询失败，请检查网络、Token、Webhook 或其他轮询实例。'
            exit 1
        fi
        while IFS=$'\t' read -r id update; do
            [[ -n $id ]] || continue
            [[ ! -e $CONFIG_DIR/.remote-locked ]] || exit 0
            [[ $id =~ ^[0-9]{1,15}$ ]] || exit 1
            (( id >= offset )) || continue
            # 在执行前持久化游标，崩溃或回复丢失也不会重复清零。锁内同时复核授权。
            update_config --arg admin "$tg_admin" --argjson since "$tg_since" --argjson old "$offset" --argjson next "$((id+1))" '
                select(.notifications.telegram.control | .enabled == true and .admin_id == $admin and .since == $since and .offset == $old)
                | .notifications.telegram.control |= (.offset = $next | .last_update = (now | floor))' || exit 0
            offset=$((id+1))
            [[ $update != - ]] || continue
            if ! tg_dispatch "$update" "$id"; then
                log_notification "Telegram 面板处理失败 (update $id)"
                # 非管理员请求的错误不应发往管理员私聊。
                if jq -e --arg id "$tg_admin" '((.message.from.id // .callback_query.from.id)|tostring)==$id' >/dev/null <<< "$update"; then
                    tg_reply '处理或回复失败，请发送 /menu 核对状态，勿重复执行修改。' || true
                fi
            fi
        done <<< "$batch"
        jq -e --argjson since "$tg_since" '.notifications.telegram.control | .enabled == true and .since == $since' "$CONFIG_FILE" >/dev/null || exit 0
    done
)
