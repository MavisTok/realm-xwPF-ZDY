#!/bin/bash
# tg_actor、tg_since、tg_admin 来自已校验的私聊上下文。
# shellcheck disable=SC2154

tg_node_permitted() {
    [[ $1 =~ ^[1-9][0-9]{0,4}$ ]] || return 1
    jq -e --arg actor "$tg_actor" --arg k "$1" --argjson since "$tg_since" '
        select(.ports[$k] != null) | .notifications.telegram.control |
        .enabled and .since==$since and (.admin_id==$actor or
          ((.viewers[$actor].ports // [] | index($k))!=null and (.viewers[$actor].editable // [] | index($k))!=null))' \
        "$CONFIG_FILE" >/dev/null
}

tg_node_driver() {
    python3 -I -B "$(dirname "${BASH_SOURCE[0]}")/singbox_node.py" "$tg_actor" "$tg_since" "$@"
}

tg_node_result() {
    local rows='[[["📋 我的端口","/list"]]]'
    if [[ $tg_actor == "$tg_admin" ]]; then rows='[[["📋 端口列表","list 0"],["🏠 主页","home"]]]'; fi
    # 变更会使原面板失效；以新端口对应的授权集合返回操作结果。
    local tg_allowed
    # shellcheck disable=SC2034
    tg_allowed=$(jq -c --arg id "$tg_actor" '.notifications.telegram.control.viewers[$id].ports // []' "$CONFIG_FILE") || return 1
    tg_panel "${1:-节点组件执行失败，请检查 Python 3 和安装文件。}" "$rows"
}

tg_node_preview() {
    local old=$1 input=$2 new addr extra revision rows label='监听 IP 不变' cancel='/list'
    if ! tg_node_permitted "$old"; then
        tg_reply '没有该单端口的修改权限。' "$tg_actor"; return
    fi
    read -r new addr extra <<< "$input"
    if [[ ! $new =~ ^[1-9][0-9]{0,4}$ || -n $extra || ( -n $addr && ( $tg_actor != "$tg_admin" || ! $addr =~ ^[0-9A-Fa-f:.]+$ ) ) ]]; then
        tg_reply '请输入新端口。仅管理员可在端口后追加本机监听 IP。' "$tg_actor"; return
    fi
    if [[ $tg_actor == "$tg_admin" ]]; then cancel="port $old"; fi
    if [[ -n $addr ]]; then label="新监听 IP：$addr"; else addr=-; fi
    if ! revision=$(tg_node_driver "$old" "$new" "$addr" preview); then
        tg_reply "${revision:-节点检查失败，请检查 Python 3 和安装文件。}" "$tg_actor"; return
    fi
    [[ $revision =~ ^[a-f0-9]{64}$ ]] || return 1
    rows=$(jq -cn --arg cancel "$cancel" --arg apply "nodeapply $old $new $addr $revision" '
        [[["取消",$cancel],["确认迁移",$apply]]]') || return 1
    tg_panel "⚠️ 确认修改 sing-box 节点？
端口：$old → $new · $label
保留累计流量、配额、限速及所有用户授权。将重启整个 sing-box 服务，其他连接也会短暂中断。请确认防火墙已放行并同步更新客户端。" "$rows" '' "$old"
}

tg_node_callback() {
    local action=$1 rev=$2 op old new addr revision text result status='成功' rows cancel='/list' tg_allowed
    read -r op old new addr revision <<< "$action"
    tg_node_permitted "$old" || return 0
    # 在执行前原子地消费本人的面板，重复点击或过期按钮不进入迁移。
    update_config --arg actor "$tg_actor" --arg rev "$rev" --arg action "$action" --argjson since "$tg_since" '
        .notifications.telegram.control as $c |
        (if $actor==$c.admin_id then $c.panel else $c.viewers[$actor].panel end) as $p |
        select($c.enabled and $c.since==$since and $p.rev==$rev and $p.expires>=now and ($p.actions|index($action))!=null) |
        if $actor==$c.admin_id then del(.notifications.telegram.control.panel)
        else del(.notifications.telegram.control.viewers[$actor].panel) end' || return 0
    if [[ $op == nodeask ]]; then
        text='发送新端口号（1024–65535）。'
        # tg_panel 在发送前通过动态作用域再次检查此用户的权限快照。
        # shellcheck disable=SC2034
        tg_allowed=$(jq -c --arg id "$tg_actor" '.notifications.telegram.control.viewers[$id].ports // []' "$CONFIG_FILE") || return 1
        if [[ $tg_actor == "$tg_admin" ]]; then
            text='发送新端口，或「新端口 本机监听IP」。仅改 IP 时填写原端口。'
            cancel="port $old"
        fi
        rows=$(jq -cn --arg back "$cancel" '[[["取消",$back]]]') || return 1
        tg_panel "节点 $old · $text
5 分钟内有效，下一步还需确认。" "$rows" node "$old"; return
    fi
    [[ $op == nodeapply && $revision =~ ^[a-f0-9]{64}$ ]] || return 1
    result=$(tg_node_driver "$old" "$new" "$addr" "$revision") || status='失败'
    log_notification "Telegram 节点修改$status 用户 $tg_actor 端口 $old → $new IP $addr ${result:-组件异常}"
    if [[ $tg_actor != "$tg_admin" ]]; then
        tg_reply "用户 $tg_actor 修改节点 $old → $new：$status。${result:-组件异常}" "$tg_admin" || true
    fi
    tg_node_result "$result"
}

# 节点管理只从管理员路由进入。回调中的操作、参数和摘要保存在服务器端。
tg_nodes() {
    local page=${1:-0} port=${2:-} nodes rows text
    if ! nodes=$(tg_node_driver list - - -); then
        tg_panel "${nodes:-无法读取节点，请检查 233boy 安装。}" '[[["🏠 主页","home"]]]'; return
    fi
    if [[ -n $port ]]; then
        if ! text=$(jq -er --arg p "$port" '.[] | select(.port==$p) |
            "\(.protocol) · \(.port)\n监听地址：\(.address)\n" +
            (if .paused then "⏸ 已暂停" elif .listening then "🟢 监听中" else "⚠️ 未监听" end) +
            (if .monitored then " · 已监控" else " · 无独立监控" end)' <<< "$nodes"); then
            tg_nodes "$page"; return
        fi
        rows=$(jq -c --arg p "$port" --arg back "nodes $page" '.[] | select(.port==$p) | [
            [(if .paused then ["▶️ 恢复节点","nodepreview resume "+$p] else ["⏸ 暂停节点","nodepreview pause "+$p] end),
             ["🗑 删除节点","nodepreview delete "+$p]],
            [if .monitored then ["📊 端口详情","port "+$p] else ["➕ 添加监控","ask add"] end,
             if .monitored and (.paused|not) then ["🔁 修改 IP / 端口","nodeask "+$p] else empty end],
            [["◀ 节点列表",$back],["🏠 主页","home"]]
        ]' <<< "$nodes") || return 1
    else
        text="233boy · sing-box 直连节点（$(jq length <<< "$nodes")）
🟢 监听中 · ⏸ 已暂停 · ⚠️ 未监听
选择节点查看监听地址和操作。"
        rows=$(jq -c --argjson page "$page" '
            (length) as $n | ([$page,([0,(($n-1)/8|floor)]|max)]|min) as $p |
            def link($i): "nodes "+($i|tostring);
            [.[$p*8:$p*8+8][] | [[((if .paused then "⏸ " elif .listening then "🟢 " else "⚠️ " end)+.port+" · "+.protocol+
                (if .monitored then " · 已监控" else "" end)), link($p)+" "+.port]]] +
            [[if $p>0 then ["◀ 上页",link($p-1)] else empty end,
              ["🔃 刷新",link($p)], if ($p+1)*8<$n then ["下页 ▶",link($p+1)] else empty end],
             [["➕ 添加节点","nodeadd"],["🏠 主页","home"]]]' <<< "$nodes") || return 1
    fi
    tg_panel "$text" "$rows" '' "$port"
}

tg_node_add_prompt() {
    local proto=${1:-} rows
    if [[ -z $proto ]]; then
        rows=$(jq -cn '["reality","rh2","hy2","tuic","ss","trojan","anytls","socks","tcp","ws","http","quic"] |
            [range(0;length;3) as $i | .[$i:$i+3] | map([.,"nodeadd "+.])] + [[["取消","nodes 0"]]]') || return 1
        tg_panel '选择 233boy 直连协议。reality / rh2 为 VLESS REALITY，hy2 为 Hysteria2，ss 为 Shadowsocks，tcp / ws / http / quic 为 VMess。' "$rows"
    else
        tg_panel "添加 $proto 节点 · 请在 5 分钟内发送一个端口号（1–65535）。" '[[["取消","nodes 0"]]]' addnode "$proto"
    fi
}

tg_node_manage() {
    local op=$1 port=$2 proto=${3:--} expected=${4:-preview} title note result rows status=成功
    [[ $tg_actor == "$tg_admin" ]] || return 1
    case $op in
        add) title='添加'; note="协议 $proto，监听 ::（通配地址）。沿用已有单端口监控和限制，否则新建双向无限额监控。清除该端口旧授权，凭据仅在服务器查看。" ;;
        pause) title='暂停'; note='停止该节点监听。保留配置、端口监控、限制及授权。' ;;
        resume) title='恢复'; note='重新加载原节点配置，已有配额与到期限制仍然有效。' ;;
        delete) title='删除'; note='永久删除该节点配置及凭据，撤销该端口用户授权。保留监控、统计及限制。此操作不可撤销。' ;;
        *) return 1 ;;
    esac
    if [[ ! $port =~ ^[1-9][0-9]{0,4}$ || ! $proto =~ ^(-|[a-z0-9]+)$ ]]; then
        tg_reply '请输入单端口。如 /addnode reality 10001 或 /pause 10001。'; return
    fi
    result=$(tg_node_driver "$op" "$port" "$proto" "$expected") || status=失败
    if [[ $expected == preview && $status == 成功 ]]; then
        [[ $result =~ ^[a-f0-9]{64}$ ]] || return 1
        rows=$(jq -cn --arg title "$title" --arg action "nodecommit $op $port $proto $result" '
            [[["取消","nodes 0"],["确认"+$title,$action]]]') || return 1
        tg_panel "⚠️ 确认${title}节点 $port？
$note
操作可能重启整个 sing-box 服务，其他连接会短暂中断。" "$rows" '' "$port"
        return
    fi
    if [[ $expected != preview ]]; then
        log_notification "Telegram 节点${title}${status} 用户 $tg_actor 端口 $port"
    fi
    rows=$(jq -cn --arg p "$port" --slurpfile cfg "$CONFIG_FILE" '[
        [if $cfg[0].ports[$p] then ["📊 端口详情","port "+$p] else empty end,["📋 节点列表","nodes 0"],["🏠 主页","home"]]]') || return 1
    tg_panel "${result:-节点操作失败，请检查安装。}" "$rows"
}
