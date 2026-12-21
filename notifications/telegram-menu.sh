#!/bin/bash
# tg_admin、tg_since、tg_token 来自调用方 tg_poll 的局部变量。
# shellcheck disable=SC2154
# 每人独立保留最近一张面板。回调仅传 update_id 和按钮序号，长端口组及实际操作留在本机。
# rows 的每个按钮为 [标题, 操作]，操作仅由下列菜单构造，不执行来自 Telegram 的代码。
tg_panel() {
    local text=$1 rows=$2 pending=${3:-} target=${4:-} keyboard result mid
    local method=sendMessage args=() panel_flags=()
    keyboard=$(jq -ce --arg rev "$tg_rev" '
        [ .[][][1] ] as $actions | {inline_keyboard: map(map(.[1] as $action |
            if .[2] then {text:.[0], copy_text:{text:.[2]}}
            else {text:.[0], callback_data:("dog:" + $rev + ":" + ($actions | index($action) | tostring))} end
        ))}' <<<"$rows") || return 1
    if [[ ${5:-} == true && $pending == receipt && $tg_actor == "$tg_admin" ]]; then
        panel_flags=(--join-block)
    elif [[ -n $tg_mid && ${tg_join_block:-false} != true ]]; then
        method=editMessageText
        args=(-d "message_id=$tg_mid")
    fi
    # 采集期间本机菜单可能删除或重建端口，发送前再次复核只读用户的授权集合。
    if [[ $tg_actor != "$tg_admin" ]]; then
        jq -e --arg actor "$tg_actor" --argjson since "$tg_since" --argjson allowed "$tg_allowed" '
            .notifications.telegram.control | .enabled and .since==$since and .viewers[$actor].ports==$allowed' \
            "$CONFIG_FILE" >/dev/null || return 0
    fi
    result=$(tg_api "$method" "${panel_flags[@]}" -d "chat_id=$tg_actor" "${args[@]}" --data-urlencode "text=$text" \
        --data-urlencode "reply_markup=$keyboard") || return 1
    mid=$(jq -er 'select(.ok == true) | .result.message_id | select(type=="number")' <<< "$result") || return 1
    update_config --arg admin "$tg_admin" --arg actor "$tg_actor" --argjson since "$tg_since" --arg rev "$tg_rev" --arg mid "$mid" \
        --arg pending "$pending" --arg target "$target" --argjson rows "$rows" '
        select(.notifications.telegram.control | .enabled and .admin_id == $admin and .since == $since) |
        {rev:$rev, mid:$mid, actions:[$rows[][][1]], expires:(now + 300 | floor)} as $panel |
        if $actor == $admin then
            .notifications.telegram.control.panel = ($panel + {pending:$pending, target:$target, snapshot:.ports[$target]})
        else
            select(.notifications.telegram.control.viewers[$actor].ports | length > 0) |
            .notifications.telegram.control.viewers[$actor].panel = ($panel + {pending:$pending,target:$target})
        end'
}

tg_home() {
    local summary traffic
    summary=$(jq -r '"🐕 端口流量狗 · " + (.notifications.telegram.server_name // "") +
        "\n📡 监控项：" + ((.ports | del(.["00"]) | length) | tostring)' "$CONFIG_FILE") || return 1
    traffic=$(get_port_monthly_usage "$VPS_PORT_ID") || return 1
    tg_panel "$summary
📊 整机本期流量：$(format_bytes "$traffic")
🕒 $(get_beijing_time '+%F %T') 北京时间" '[
        [["📊 流量总览","status 0"],["📋 端口列表","list 0"]],
        [["➕ 添加监控","ask add"],["🔍 查询端口","ask port"]],
        [["📦 配额管理","list 0 quota"],["🚦 限速管理","list 0 rate"]],
        [["📅 到期管理","list 0 expiry"],["🔄 重置流量","list 0 reset"]],
        [["🔔 通知设置","notify"],["🔃 刷新状态","home"]],
        [["🌐 节点管理","nodes 0"],["➕ 添加节点","nodeadd"]],
        [["🖥 设备管理","fleet list"],["🔀 Realm 管理","fleet realm local"]],
        [["⬆️ 程序升级","fleet preview local upgrade"],["📦 版本与进度","fleet version local"]],
        [["👥 用户管理","users 0"],["📖 命令帮助","help"]]
    ]'
}

tg_ports_page() {
    local view=$1 page=$2 mode=${3:-} row rows text item route title count pages start port label
    local keys=()
    mapfile -t keys < <(get_monitored_ports)
    count=${#keys[@]}
    pages=$(( (count + 7) / 8 ))
    (( pages > 0 )) || pages=1
    (( page < pages )) || page=$((pages - 1))
    start=$(( page * 8 ))
    case $mode in
        quota) title='设置配额' ;; rate) title='设置限速' ;;
        expiry) title='设置到期日' ;; reset) title='重置流量' ;;
        *) title='端口列表' ;;
    esac
    if [[ $view == status ]]; then
        title='流量总览'
        if (( count > 0 )); then get_nft_table_dump || return 1; fi
    fi
    text="$title · 第 $((page+1))/$pages 页 · 共 $count 项"
    if [[ $view == status ]]; then text+=$'\n'"$(tg_detail "$VPS_PORT_ID")"; fi
    if (( count == 0 )); then text+=$'\n暂无端口监控，可点击下方添加。'; else text+=$'\n点击监控项继续：'; fi
    rows='[]'
    for port in "${keys[@]:start:8}"; do
        label=$(jq -r --arg k "$port" '($k + "  " + (.ports[$k].remark // "")) | .[:40]' "$CONFIG_FILE") || return 1
        if [[ $view == status ]]; then
            item=$(get_port_monthly_usage "$port") || return 1
            label="$(format_bytes "$item") · $label"
        fi
        case $mode in
            reset) route="warn reset $port" ;;
            quota|rate|expiry) route="ask $mode $port" ;;
            *) route="port $port" ;;
        esac
        rows=$(jq -c --arg caption "$label" --arg route "$route" '. + [[[$caption,$route]]]' <<< "$rows") || return 1
    done
    row=$(jq -cn --arg view "$view" --arg mode "$mode" --argjson p "$page" --argjson n "$pages" '
        def link($i): $view + " " + ($i|tostring) + " " + $mode;
        [if $p>0 then ["◀ 上页",link($p-1)] else empty end,
         ["🔃 刷新",link($p)], if $p+1<$n then ["下页 ▶",link($p+1)] else empty end]') || return 1
    rows=$(jq -c --argjson nav "$row" '. + [$nav,[["➕ 添加","ask add"],["🏠 主页","home"]]]' <<< "$rows") || return 1
    tg_panel "$text" "$rows"
}

tg_port_panel() {
    local port=$1 text=$2 rows paused=false
    if node_paused "$port"; then paused=true; fi
    if [[ $port == "$VPS_PORT_ID" ]]; then
        rows='[[["🔃 刷新","port 00"],["🏠 主页","home"]]]'
    else
        rows=$(jq -cn --arg p "$port" --argjson paused "$paused" '[
            [["📝 备注","ask remark "+$p],["📦 配额","ask quota "+$p]],
            [["🚦 限速","ask rate "+$p],["📅 到期日","ask expiry "+$p]],
            [["🔄 清零流量","warn reset "+$p],["🗑 删除监控","warn delete "+$p]],
            (if ($p|test("^[1-9][0-9]{0,4}$")) then [["🌐 节点管理","nodes 0 "+$p],
                (if $paused then ["▶️ 恢复节点","nodepreview resume "+$p] else ["🔁 修改节点 IP / 端口","nodeask "+$p] end)] else empty end),
            [["🔃 刷新","port "+$p],["📋 列表","list 0"],["🏠 主页","home"]]
        ]') || return 1
    fi
    tg_panel "$text" "$rows" '' "$port"
}

tg_prompt() {
    local op=$1 port=${2:-} question back='home' rows presets='[]'
    if [[ -n $port ]]; then back="port $port"; fi
    case $op in
        add) question='发送端口和可选备注，例如：443 网站、80,443 网站 或 8000-8010。默认双向统计。' ;;
        port) question='发送完整监控项，例如 443、80,443 或 00（整机）。' ;;
        remark) question='发送新备注，最多 96 字。'; presets='["-"]' ;;
        quota) question='发送月配额，例如 100GB，0 取消。低于已用量可能阻断连接。'; presets='["100GB","500GB","1TB","0"]' ;;
        rate) question='发送带宽限制，例如 20Mbps，0 取消。'; presets='["10Mbps","20Mbps","100Mbps","0"]' ;;
        expiry) question='发送截止日期 YYYY-MM-DD，0 取消。今天或更早的日期会立即阻断。'; presets='["0"]' ;;
        *) return 1 ;;
    esac
    rows=$(jq -cn --argjson presets "$presets" --arg op "$op" --arg p "$port" --arg back "$back" '
        [if ($presets|length)>0 then ($presets | map([
            (if .=="0" then "取消限制" elif .=="-" then "清空备注" else . end),
            ("set "+$op+" "+$p+" "+.)])) else empty end,
        [["取消",$back],["🏠 主页","home"]]]') || return 1
    tg_panel "${port:+监控项 $port · }$question
请在 5 分钟内发送一条消息，或点取消。" "$rows" "$op" "$port"
}

tg_warning() {
    local op=$1 port=$2 action rows
    case $op in
        reset) action='清零流量统计和已用配额' ;;
        delete) action='删除监控、清零统计并解除限制' ;;
        *) return 1 ;;
    esac
    rows=$(jq -cn --arg op "$op" --arg p "$port" '[[["取消","port "+$p],["确认执行","confirm "+$op+" "+$p]]]') || return 1
    tg_panel "⚠️ 确定要对 $port $action？此操作无法撤销。" "$rows" '' "$port"
}

tg_notifications() {
    local choice=${1:-} text rows
    case $choice in
        on|off|1m|15m|30m|1h|2h|6h|12h|24h)
            update_config --arg v "$choice" '.notifications.telegram.status_notifications |= (
                if $v=="on" or $v=="off" then .enabled=($v=="on") | .interval=(.interval // "1h")
                else .interval=$v end)' || return 1
            setup_telegram_notification_cron || return 1
            log_notification "Telegram 修改定时推送 $choice" ;;
        '') ;;
        *) return 1 ;;
    esac
    text=$(jq -r '.notifications.telegram | "🔔 定时推送 · " + (if .status_notifications.enabled then "已开启" else "已关闭" end)
        + "\n间隔：" + (.status_notifications.interval // "1h") + " · 目标：" + (.chat_id|tostring)
        + "\n调整间隔不会自动开启推送，不影响双向管理。"' "$CONFIG_FILE") || return 1
    rows=$(jq -c '.notifications.telegram.status_notifications | [
        [if .enabled then ["关闭推送","notify off"] else ["开启推送","notify on"] end],
        (["1m","15m","30m","1h"]|map([.,"notify "+.])),
        (["2h","6h","12h","24h"]|map([.,"notify "+.])),[["🏠 主页","home"]]]' "$CONFIG_FILE") || return 1
    tg_panel "$text" "$rows"
}

# 目标绑定和确认摘要只保存在本机面板。来自聊天的参数只能进入查询或预览。
tg_device_driver() {
    python3 -I -B "${SCRIPT_PATH%/*}/notifications/device.py" panel "$tg_actor" "$tg_since" "$@"
}

tg_device_panel() {
    local data text rows pending target command_block
    [[ $tg_actor == "$tg_admin" ]] || return 1
    data=$(tg_device_driver "$@") || {
        tg_reply '设备模块异常，请检查安装。'; return
    }
    text=$(jq -er '.text' <<<"$data") || return 1
    rows=$(jq -ce '.rows' <<<"$data") || return 1
    pending=$(jq -r '.pending' <<<"$data") || return 1
    target=$(jq -r '.target' <<<"$data") || return 1
    command_block=$(jq -r '.command_block == true' <<<"$data") || return 1
    tg_panel "$text" "$rows" "$pending" "$target" "$command_block"
}

# 文字命令、快捷值和自由输入都经过原有的端口校验、加锁和执行路径。
tg_run_input() {
    local text=$1 cmd target rest reply port
    read -r cmd target rest <<< "$text"
    # BotFather 的菜单仅发送命令名，参数由原有的输入面板收集。
    if [[ -z $target ]]; then
        case $cmd in
            /add|/port) tg_prompt "${cmd#/}"; return ;;
            /quota|/rate|/expiry) tg_ports_page list 0 "${cmd#/}"; return ;;
            /addnode) tg_node_add_prompt; return ;;
        esac
    fi
    case $cmd in
        /start|/menu|/cancel) tg_home; return ;;
        /help) tg_panel "$(tg_help)" '[[["🏠 主页","home"]]]'; return ;;
        /list|/status) tg_ports_page "${cmd#/}" 0; return ;;
        /delete|/reset)
            if [[ ${2:-} != button ]] && port=$(tg_port_key "$target") &&
                jq -e --arg p "$port" '.ports[$p]' "$CONFIG_FILE" >/dev/null; then
                tg_warning "${cmd#/}" "$port"; return
            fi ;;
        /devices) tg_device_panel list; return ;;
        /adddevice)
            if [[ -z $target ]]; then tg_device_panel guide
            else
                local fields
                read -ra fields <<< "$text"
                tg_device_panel begin "${fields[@]:1}"
            fi
            return ;;
        /realm)
            local words
            read -ra words <<< "$text"
            tg_device_panel realmcmd "${words[@]:1}"
            return ;;
        /device|/update|/upgrade|/version)
            if [[ -n $rest || ( -n $target && ! $target =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,23}$ ) ]]; then
                tg_reply "用法：$cmd 或 $cmd hk"; return
            fi
            case $cmd in
                /device) tg_device_panel info "${target:-local}" ;;
                /version) tg_device_panel version "${target:-local}" ;;
                *) tg_device_panel preview "${target:-local}" upgrade ;;
            esac
            return ;;
        /users) tg_users_page 0; return ;;
        /grant|/revoke|/grantmove|/revokemove) tg_access_change "${cmd#/}" "$target" "$rest"; return ;;
        /nodes) tg_nodes 0; return ;;
        /addnode) tg_node_manage add "$rest" "$target"; return ;;
        /pause|/resume|/delnode)
            if [[ -n $rest ]]; then tg_reply '请只填写一个端口。'; return; fi
            if [[ $cmd == /delnode ]]; then cmd=/delete; fi
            tg_node_manage "${cmd#/}" "$target"; return ;;
        /node|/move) tg_node_preview "$target" "$rest"; return ;;
    esac
    reply=$(tg_command "$text" "${2:-}") || return 1
    case $cmd in
        /port|/add|/quota|/rate|/expiry|/remark|/reset|/delete)
            if [[ $target == 00 && $cmd == /port ]]; then port=00; else port=$(tg_port_key "$target") || port=''; fi
            if [[ -n $port ]] && jq -e --arg k "$port" '.ports[$k]' "$CONFIG_FILE" >/dev/null; then
                tg_port_panel "$port" "$reply"; return
            fi ;;
    esac
    if (( ${#reply} > 2000 )); then
        tg_reply "$reply" || return 1
        reply='以上为查询结果。'
    fi
    tg_panel "$reply" '[[["📋 端口列表","list 0"],["🏠 主页","home"]]]'
}

tg_route() {
    local action arg port value
    read -r action arg port value <<< "$1"
    case $action in
        home) tg_home ;;
        fleet)
            local fields
            read -ra fields <<< "$1"
            tg_device_panel "${fields[@]:1}" ;;
        help) tg_run_input /help ;;
        list|status) tg_ports_page "$action" "$arg" "$port" ;;
        port) tg_run_input "/port $arg" ;;
        ask) tg_prompt "$arg" "$port" ;;
        warn) tg_warning "$arg" "$port" ;;
        confirm) tg_run_input "/$arg $port" button ;;
        set) tg_run_input "/$arg $port $value" ;;
        notify) tg_notifications "$arg" ;;
        nodes) tg_nodes "$arg" "$port" ;;
        nodeadd) tg_node_add_prompt "$arg" ;;
        nodepreview) tg_node_manage "$arg" "$port" ;;
        nodecommit)
            local proto revision
            read -r proto revision <<< "$value"
            [[ $revision =~ ^[a-f0-9]{64}$ ]] || return 1
            tg_node_manage "$arg" "$port" "$proto" "$revision" ;;
        users) tg_users_page "$arg" ;;
        user) tg_user_detail "$arg" "$port" ;;
        access) tg_access_prompt "$arg" ;;
        revoke) tg_access_change revoke "$arg" "$port" ;;
        remove_user) tg_remove_user_prompt "$arg" ;;
        *) return 1 ;;
    esac
}

tg_dispatch() {
    local update=$1 tg_rev=$2 tg_mid='' text query data rev slot action op target reply_to tg_actor tg_join_block=false
    [[ ! -e $CONFIG_DIR/.remote-locked ]] || return 0
    tg_actor=$(jq -er '(.callback_query.from.id // .message.from.id) | select(type=="number") | tostring' <<< "$update") || return 0
    [[ $tg_actor =~ ^[1-9][0-9]{0,15}$ ]] || return 0
    # get_nft_table_dump 通过 Bash 动态作用域读写该缓存；刷新时不复用上一页快照。
    # shellcheck disable=SC2034
    local NFT_TABLE_CACHE=''
    if jq -e '.callback_query' >/dev/null <<< "$update"; then
        # callback_query 没有点击时间，必须验证来源、当前消息、版本和面板有效期。
        query=$(jq -er --arg id "$tg_actor" --arg bot "${tg_token%%:*}" '
            .callback_query | select(.from.is_bot == false and (.from.id|tostring) == $id
                and .message.chat.type == "private" and (.message.chat.id|tostring) == $id
                and (.message.from.id|tostring) == $bot and .message.date > 0
                and (.data|type) == "string" and (.id|type) == "string")
            | [.id,.message.message_id,.data] | @tsv' <<< "$update") || return 0
        IFS=$'\t' read -r query tg_mid data <<< "$query"
        [[ $data =~ ^dog:([0-9]{1,15}):([0-9]{1,2})$ ]] || return 0
        rev=${BASH_REMATCH[1]}; slot=${BASH_REMATCH[2]}
        action=$(jq -er --arg actor "$tg_actor" --arg admin "$tg_admin" --arg rev "$rev" --arg mid "$tg_mid" --argjson slot "$slot" '
            .notifications.telegram.control as $c | select($c.enabled and $c.admin_id==$admin) |
            (if $actor==$admin then $c.panel else $c.viewers[$actor].panel end) as $p |
            select($p.rev==$rev and $p.mid==$mid and $p.expires>=now) |
            select(if $actor==$admin then $p.snapshot==.ports[$p.target] else ($c.viewers[$actor].ports|length)>0 end) |
            ($p.actions[$slot] // empty) as $action | [($p.pending == "receipt"), $action] | @tsv' "$CONFIG_FILE") || {
            tg_api answerCallbackQuery -d "callback_query_id=$query" --data-urlencode 'text=面板已失效，请发送 /menu 重新打开。' >/dev/null || true
            return 0
        }
        tg_api answerCallbackQuery -d "callback_query_id=$query" >/dev/null || true
        [[ ! -e $CONFIG_DIR/.remote-locked ]] || return 0
        # Never edit sensitive data into the unprotected, copyable installer message.
        IFS=$'\t' read -r tg_join_block action <<<"$action"
        # 写操作只从已经绑定用户、消息和版本的服务端按钮进入，绝不解析聊天中的确认串。
        if [[ $action == 'nodeask '* || $action == 'nodeapply '* ]]; then
            tg_node_callback "$action" "$rev"; return
        fi
        if [[ $tg_actor != "$tg_admin" ]]; then tg_viewer "$action"; return; fi
    else
        text=$(tg_message "$update" "$tg_actor") || return 0
        if [[ $tg_actor != "$tg_admin" && $text != /id && $text != /start ]] &&
            ! jq -e --arg actor "$tg_actor" '.notifications.telegram.control.viewers[$actor].ports | length > 0' "$CONFIG_FILE" >/dev/null; then
            return 0
        fi
        if [[ $text == /id ]]; then tg_reply "你的 Telegram ID：$tg_actor" "$tg_actor"; return; fi
        if [[ $tg_actor != "$tg_admin" ]]; then
            if [[ $text != /* ]]; then
                target=$(jq -er --arg id "$tg_actor" --arg reply "$(jq -r '.message.reply_to_message.message_id // ""' <<< "$update")" '
                    .notifications.telegram.control.viewers[$id].panel |
                    select(.pending=="node" and .expires>=now and ($reply=="" or .mid==$reply)) | .target' "$CONFIG_FILE") || return 0
                text="/move $target $text"
            fi
            tg_viewer "$text"; return
        fi
        if [[ $text != /* ]]; then
            reply_to=$(jq -r '.message.reply_to_message.message_id // ""' <<< "$update") || return 0
            op=$(jq -er --arg reply "$reply_to" '.notifications.telegram.control.panel as $p |
                select($p.pending != "" and $p.expires>=now and $p.snapshot==.ports[$p.target]
                    and ($reply == "" or $reply == $p.mid)) |
                [$p.pending,$p.target] | @tsv' "$CONFIG_FILE") || {
                if jq -e '.notifications.telegram.control.panel.pending | strings | length > 0' "$CONFIG_FILE" >/dev/null; then
                    tg_reply '输入提示已失效或回复了其他消息，请发送 /menu 重新选择。'
                fi
                return 0
            }
            IFS=$'\t' read -r op target <<< "$op"
            case $op in
                askrule|askedit|asknode|askdevice|receipt) ;;
                add|port|grant|revoke|grantmove|revokemove) text="/$op $text" ;;
                quota|rate|expiry|remark|node|addnode) text="/$op $target $text" ;;
                *) return 0 ;;
            esac
        fi
    fi
    # 先消费面板，即使回复失败或用户连续点击也不重复执行确认。
    update_config --arg admin "$tg_admin" --argjson since "$tg_since" --arg rev "${rev:-}" '
        select(.notifications.telegram.control | .enabled and .admin_id==$admin and .since==$since) |
        .notifications.telegram.control.panel as $p |
        select($rev=="" or ($p.rev==$rev and $p.expires>=now and $p.snapshot==.ports[$p.target])) |
        del(.notifications.telegram.control.panel)' || return 1
    if [[ -n $tg_mid ]]; then
        tg_route "$action"
    elif [[ ${op:-} == askdevice ]]; then
        local fields
        read -ra fields <<< "$text"
        tg_device_panel begin "${fields[@]}"
    elif [[ ${op:-} == receipt ]]; then
        tg_device_panel pair "$target" "$text"
    elif [[ ${op:-} == askedit ]]; then
        local params
        read -ra params <<< "$text"
        tg_device_panel preview "${target%:*}" edit "${target##*:}" "${params[@]}"
    elif [[ ${op:-} == askrule || ${op:-} == asknode ]]; then
        local values operation=create
        [[ $op != asknode ]] || operation=add
        read -ra values <<< "$text"
        tg_device_panel preview "$target" "$operation" "${values[@]}"
    else
        tg_run_input "$text"
    fi
}
