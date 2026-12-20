#!/bin/bash
# tg_dispatch 负责验证私聊来源，tg_actor 为当前发送者；只有管理员可进入授权管理。
# shellcheck disable=SC2154

tg_users_page() {
    local page=${1:-0} count rows
    count=$(jq -r '.notifications.telegram.control.viewers | length' "$CONFIG_FILE") || return 1
    rows=$(jq -c --argjson page "$page" '
        (.notifications.telegram.control.viewers // {} | to_entries | sort_by(.key)) as $users |
        ($page*8) as $start |
        [$users[$start:$start+8][] | [[(.key + " · " + (.value.ports|length|tostring) + " 项"),"user "+.key+" 0"]]] +
        [[if $page>0 then ["◀ 上页","users "+($page-1|tostring)] else empty end,
          ["刷新","users "+($page|tostring)],
          if ($users|length)>$start+8 then ["下页 ▶","users "+($page+1|tostring)] else empty end],
         [["➕ 授权","access grant"],["➖ 撤销","access revoke"]],
         [["🔑 允许换端口","access grantmove"],["收回换端口","access revokemove"]],[["🏠 主页","home"]]]' "$CONFIG_FILE") || return 1
    tg_panel "👥 用户管理 · 共 $count 人
让用户私聊机器人发送 /id 获取个人数字 ID。点击用户可查看或收回权限。
默认只读。另授换端口权限后可改自己的单端口，不能改 IP。" "$rows"
}

tg_user_detail() {
    local uid=$1 page=${2:-0} rows
    rows=$(jq -ce --arg uid "$uid" --argjson page "$page" '
        .notifications.telegram.control.viewers[$uid] as $u | $u.ports as $ports | select(($ports|length)>0) |
        ($page*8) as $start |
        [$ports[$start:$start+8][] as $p | [["收回 · "+$p+(if (($u.editable // [])|index($p))!=null then " 🔑" else "" end),"revoke "+$uid+" "+$p]]] +
        [[if $page>0 then ["◀ 上页","user "+$uid+" "+($page-1|tostring)] else empty end,
          ["👥 用户管理","users 0"],
          if ($ports|length)>$start+8 then ["下页 ▶","user "+$uid+" "+($page+1|tostring)] else empty end],
         [["移除用户","remove_user "+$uid],["🏠 主页","home"]]]' "$CONFIG_FILE") || { tg_users_page 0; return; }
    tg_panel "用户 $uid · 第 $((page+1)) 页
🔑 表示可换端口。点击监控项立即收回该项全部权限。收回最后一项会自动移除用户。" "$rows"
}

tg_remove_user_prompt() {
    local uid=$1 rows
    rows=$(jq -cn --arg uid "$uid" '[[["取消","user "+$uid+" 0"],["确认移除","revoke "+$uid+" all"]]]') || return 1
    tg_panel "确认收回 $uid 的所有查询权限？不会删除端口监控。" "$rows"
}

tg_access_prompt() {
    local op=$1 title='增加授权'
    case $op in
        revoke) title='撤销授权（全部撤销可用 all）' ;;
        grantmove) title='为已有查询权限的用户开启自助换端口（仅单端口，会重启整个 sing-box 服务）' ;;
        revokemove) title='收回自助换端口权限（保留查询）' ;;
    esac
    tg_panel "$title · 请在 5 分钟内发送：个人 ID 监控项 [更多监控项]
例如：123456789 443 8000-8010
空格分隔独立项，逗号表示同一个端口组。不可授权 00。" '[[["取消","users 0"],["🏠 主页","home"]]]' "$op"
}

tg_access_change() {
    local op=$1 uid=$2 input=$3 port key keys_json title='已增加授权' reason='' rows
    local requested=() keys=()
    rows='[[["👥 用户管理","users 0"],["🏠 主页","home"]]]'
    [[ $tg_actor == "$tg_admin" && $op =~ ^(grant|revoke|grantmove|revokemove)$ ]] || return 1
    if [[ ! $uid =~ ^[1-9][0-9]{0,15}$ || $uid == "$tg_admin" || -z $input ]]; then
        tg_panel '请输入非管理员的个人数字 ID 和监控项，例如：123456789 443 8080。' "$rows"; return
    fi
    case $op in
        revoke) title='已撤销授权' ;;
        grantmove) title='已允许自助换端口' ;;
        revokemove) title='已收回自助换端口权限' ;;
    esac
    if [[ $op != revoke || $input != all ]]; then
        read -ra requested <<< "$input"
        for port in "${requested[@]}"; do
            key=$(tg_port_key "$port") || { tg_panel '监控项无效。整机 00 不可授权。' "$rows"; return; }
            keys+=("$key")
        done
    fi
    keys_json=$(jq -cn --args '$ARGS.positional | unique' "${keys[@]}") || return 1
    # 在配置锁内复核身份、监控项和推送目标。批量操作要么全部生效，要么全部拒绝。
    if ! update_config --arg uid "$uid" --arg op "$op" --arg admin "$tg_admin" --argjson since "$tg_since" --argjson keys "$keys_json" '
        .notifications.telegram as $tg | $tg.control as $ctl |
        select($ctl.enabled and $ctl.admin_id==$admin and $ctl.since==$since and $uid!=$admin) |
        ($ctl.viewers[$uid].ports // []) as $old | .ports as $ports |
        ($ctl.viewers[$uid].editable // []) as $edits |
        (if $op=="grantmove" or $op=="revokemove" then
            select(($keys|length)>0 and (($keys-$old)|length)==0 and all($keys[]; test("^[1-9][0-9]{0,4}$"))) |
            select($op=="revokemove" or all($ctl.viewers|to_entries[]; .key==$uid or
                (((.value.editable // []) - $keys) == (.value.editable // [])))) | $old
         elif $op=="grant" then
            select(($tg.chat_id|tostring|sub("^0+";""))!=$uid and ($keys|length)>0 and all($keys[]; .!="00" and $ports[.]!=null)) |
            ($old + $keys | unique)
         else
            select(($old|length)>0 and (($keys-$old)|length)==0) |
            (if ($keys|length)==0 then [] else $old-$keys end)
         end) as $new |
        if ($new|length)==0 then del(.notifications.telegram.control.viewers[$uid])
        else .notifications.telegram.control.viewers[$uid]={ports:$new,editable:(
            if $op=="grantmove" then ($edits+$keys|unique)
            elif $op=="revokemove" then $edits-$keys else $edits-($old-$new) end)} end'; then
        reason='请检查监控项和原有权限。换端口需先授予查询权限，同一单端口只能有一名自助修改者。批量操作未生效。'
        if jq -e --arg uid "$uid" '(.notifications.telegram.chat_id|tostring|sub("^0+";""))==$uid' "$CONFIG_FILE" >/dev/null; then
            reason='此 ID 是全量通知接收者，请先在服务器更换通知目标。'
        fi
        tg_panel "$reason" "$rows"; return
    fi
    log_notification "Telegram $title 用户 $uid 监控项 $input"
    tg_panel "$title · 用户 $uid
监控项：$input" "$rows"
}

# 独立的只读入口。不复用管理员的命令路由、详情标签、全量列表或通知模板。
tg_viewer() {
    local input=$1 cmd arg extra port tg_allowed count page=0 start rows label traffic mode incoming outgoing total info text access='只读'
    local nav='[[["📊 我的流量","/status"],["📋 我的端口","/list"]]]'
    local keys=()
    read -r cmd arg extra <<< "$input"
    tg_allowed=$(jq -ce --arg id "$tg_actor" --argjson since "$tg_since" '
        .ports as $ports | .notifications.telegram.control |
        select(.enabled and .since==$since and .admin_id!=$id) |
        [.viewers[$id].ports[]? | select(.!="00" and $ports[.]!=null)] | select(length>0)' "$CONFIG_FILE") || {
        if [[ $cmd == /start ]]; then tg_reply "尚未授权。请将个人 ID $tg_actor 提供给管理员。" "$tg_actor"; fi
        return 0
    }
    mapfile -t keys < <(jq -r '.[]' <<< "$tg_allowed")
    count=${#keys[@]}
    case $cmd in
        /move) tg_node_preview "$arg" "$extra"; return ;;
        /start|/menu|/list|/status|/cancel)
            if [[ $arg =~ ^[1-9][0-9]{0,5}$ ]] && (( arg*8 < count )); then page=$arg; fi
            start=$((page*8))
            text="📊 我的监控项 · 第 $((page+1))/$(((count+7)/8)) 页
点击端口查看入站、出站和本期计费流量。"
            rows='[]'
            if [[ $cmd != /list ]]; then
                get_nft_table_dump || { tg_panel '流量暂不可用，请稍后刷新。' "$nav"; return; }
            fi
            for port in "${keys[@]:start:8}"; do
                label=$port
                if [[ $cmd != /list ]]; then
                    traffic=$(get_port_monthly_usage "$port") || return 1
                    label="$port · $(format_bytes "$traffic")"
                fi
                rows=$(jq -c --arg caption "$label" --arg p "$port" '. + [[[$caption,"/port "+$p]]]' <<< "$rows") || return 1
            done
            rows=$(jq -c --arg cmd "$cmd" --argjson page "$page" --argjson count "$count" '
                def link($p): $cmd+" "+($p|tostring);
                . + [[if $page>0 then ["◀ 上页",link($page-1)] else empty end,
                    ["🔃 刷新",link($page)], ["帮助","/help"],
                    if ($page+1)*8<$count then ["下页 ▶",link($page+1)] else empty end]]' <<< "$rows") || return 1
            tg_panel "$text" "$rows" ;;
        /port)
            # 未授权和不存在返回完全相同的提示，不能通过猜测端口枚举他人监控。
            if [[ -n $extra ]] || ! port=$(tg_port_key "$arg") || ! jq -e --arg k "$port" 'index($k)!=null' >/dev/null <<< "$tg_allowed"; then
                tg_panel '无权查看该监控项，请从我的端口中选择。' "$nav"; return
            fi
            get_nft_table_dump || { tg_panel '流量暂不可用，请稍后刷新。' "$nav"; return; }
            read -r incoming outgoing <<< "$(get_nftables_counter_data "$port")"
            mode=$(jq -er --arg k "$port" '.ports[$k].billing_mode // "double"' "$CONFIG_FILE") || return 1
            total=$(calculate_total_traffic "$incoming" "$outgoing" "$mode") || return 1
            info=$(jq -er --arg id "$tg_actor" --arg k "$port" '
                select(.notifications.telegram.control.viewers[$id].ports | index($k)!=null) |
                .ports[$k] | select(.!=null) | "月配额：" + (if (.quota.monthly_limit // "unlimited")=="unlimited" then "不限" else .quota.monthly_limit end)
                + (if .quota.reset_day then " · 每月 \(.quota.reset_day) 日重置" else "" end)' "$CONFIG_FILE") || return 1
            if [[ $mode == single ]]; then incoming='未统计（单向）'; else incoming=$(format_bytes "$incoming"); fi
            rows=$(jq -cn --arg p "$port" '[[["🔃 刷新","/port "+$p],["📋 我的端口","/list"]]]') || return 1
            if node_paused "$port"; then
                access='⏸ 节点已暂停'
            elif tg_node_permitted "$port"; then
                access='可换端口'
                rows=$(jq -c --arg p "$port" '. + [[["🔁 修改端口","nodeask "+$p]]]' <<< "$rows") || return 1
            fi
            tg_panel "监控项 $port · $access
本期流量：$(format_bytes "$total")
入站：$incoming · 出站：$(format_bytes "$outgoing")
$info
$(get_beijing_time '+%F %T') 北京时间" "$rows" ;;
        /*) tg_panel '发送 /status 查看流量，/list 查看列表，/port 443 查看详情。获单独授权后可用 /move 443 8443 修改端口。' "$nav" ;;
        *) return 0 ;;
    esac
}
