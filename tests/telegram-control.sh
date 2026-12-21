#!/usr/bin/env bash
# 离线回归：只在临时目录读写；不访问 Telegram、系统 crontab 或真实网卡。
set -euo pipefail
cd "$(dirname "$0")/.."
(( BASH_VERSINFO[0] >= 5 )) || { echo '请用 Bash 5 运行'; exit 1; }
sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT
# 保留主脚本实际的配置写入、解析和格式化函数，不执行安装入口。
# shellcheck disable=SC1090
source <(awk -v dir="$sandbox" '/^readonly CONFIG_DIR=/{print "readonly CONFIG_DIR=\"" dir "\""; next} /^main "\$@"/{exit} {print}' port-traffic-dog.sh)
source notifications/telegram-control.sh
if [[ $OSTYPE == darwin* ]]; then
    flock() { :; }
    mv() { if [[ $1 == -fT ]]; then shift; fi; command mv "$@"; }
    get_beijing_time() { if [[ $1 == -Iseconds ]]; then echo 2026-01-01; else date "$@"; fi; }
fi
dog_destination() { echo '::192.0.2.1:443'; }
sync_dog_cron() {
    [[ ${defer_cron:-0} != 1 ]] || return 0
    python3 -B - "$sandbox" <<'PY'
from pathlib import Path
import sys, subprocess
from notifications import maintenance as m
m.D = Path(sys.argv[1])
def fake(args, **kw):
    if tuple(args) == ('crontab', '-'):
        (m.D/'cron').write_bytes(kw['input'])
    else:
        assert list(args) == ['crontab', '-l']
    return subprocess.CompletedProcess(args, 0, (m.D/'cron').read_bytes(), b'')
m.subprocess.run = fake
m.main('install-cron')
PY
}
nft() {
    case $1 in
        list) awk '1' "$sandbox/nft" ;;
        reset) echo "$*" >> "$sandbox/resets"; [[ ! -f $sandbox/fail ]] ;;
        *) return 1 ;;
    esac
}
add_nftables_rules() {
    local name
    name="port_$(get_counter_key "$1")_out"
    printf 'counter %s {\npackets 1 bytes 42\n}\ncounter name "%s"\n' "$name" "$name" >> "$sandbox/nft"
}
remove_nftables_rules() { echo 'table inet monitor {' > "$sandbox/nft"; }
remove_nftables_quota() { :; }
apply_nftables_quota() { echo "quota name \"port_${1}_quota\"" >> "$sandbox/nft"; }
remove_expiry_block() { :; }
apply_tc_limit() { [[ $2 == 20mbit ]]; }
remove_tc_limit() { :; }
tg_api() {
    case $1 in
        getUpdates)
            [[ $* == *callback_query* ]] || return 1
            if [[ $* == *offset=-1* ]]; then echo '{"ok":true,"result":[{"update_id":19}]}'
            elif [[ $* == *offset=20* ]]; then awk '1' "$sandbox/messages"
            else return 1; fi ;;
        sendMessage|editMessageText)
            echo "$*" >> "$sandbox/replies"
            local arg
            for arg in "$@"; do
                if [[ $arg == reply_markup=* ]]; then
                    printf '%s\n' "${arg#reply_markup=}" > "$sandbox/keyboard"
                fi
            done
            echo '{"ok":true,"result":{"message_id":42}}' ;;
        answerCallbackQuery) echo "$*" >> "$sandbox/answers"; echo '{"ok":true}' ;;
        *) return 1 ;;
    esac
}
assert_config() { jq -e "$1" "$CONFIG_FILE" >/dev/null || { echo "配置不符: $1"; exit 1; }; }
expect() {
    local actual
    actual=$(tg_command "$1" "${3:-}") || { echo "命令执行错误：$1"; exit 1; }
    [[ $actual == *"$2"* ]] || { echo "命令 $1 应包含 $2，实际：$actual"; exit 1; }
}
printf '%s\n' '5 0 1 * * /custom/other.sh --reset-port 8080' > "$sandbox/cron"
printf '%s\n' 'table inet monitor {' > "$sandbox/nft"
printf '%s\n' '{"ports":{"00":{"name":"整机"}},"nftables":{"table_name":"monitor","family":"inet"},"notifications":{"telegram":{"bot_token":"123:abc","chat_id":"-10","status_notifications":{"enabled":true}}}}' > "$CONFIG_FILE"
expect '/add 0' '端口无效'
expect '/delete 00 CONFIRM' '整机只读'
expect '/add 65536' '端口无效'
expect '/add 80;443' '端口无效'
expect '/add 443,80 网站' '已完成'
expect '/port 80,443' '42B'
expect '/list' '网站'
expect '/status' '整机流量'
expect '/port 00' '整机流量'
expect '/add 70-90' '操作失败' 2>/dev/null
expect '/delete 443,80 CONFIRM' '按钮确认'
assert_config '.ports["80,443"].remark == "网站"'
expect '/delete 443,80' '已删除' button
expect '/add 80' '已完成'
expect '/remark 80 "测试" <A&B> $(false)' '测试'
assert_config '.ports["80"].remark == "\"测试\" <A&B> $(false)"'
expect '/quota 80 021GB' '正整数'
expect '/quota 80 100GB' '已完成'
assert_config '.ports["80"].quota.reset_day == 1'
grep -q -- '--reset-port 8080' "$sandbox/cron"
expect '/rate 80 20Mbps' '已完成'
expect '/rate 80 30Mbps' '操作失败'
assert_config '.ports["80"].bandwidth_limit.rate == "20Mbps"'
expect '/expiry 80 invalid' '有效日期'
expect '/expiry 80 0' '已完成'
expect '/reset 80 CONFIRM' '按钮确认'
[[ ! -f $sandbox/resets ]]
expect '/reset 80' '已完成' button
grep -q 'reset quota inet monitor port_80_quota' "$sandbox/resets"
touch "$sandbox/fail"
expect '/reset 80' '操作失败' button
rm "$sandbox/fail"
tg_configure_control <<< $'1\n123456\ny' >/dev/null
assert_config '.notifications.telegram.control.offset == 20'
grep -q -- '--telegram-poll' "$sandbox/cron"
jq -n '
  def msg($i): {update_id:$i, message:{date:(now|floor),chat:{type:"private",id:123456},from:{id:123456,is_bot:false},text:"/delete 80 CONFIRM"}};
  {ok:true,result:[msg(19), (msg(20)|.message.from.id=200), (msg(21)|.message.chat.type="group"),
    (msg(22)|.message.chat.id=200), (msg(23)|.message.forward_origin={}), (msg(24)|.message.date=1),
    (msg(25)|.message.from.is_bot=true), (msg(26)|.message.text+="\n"),
    (msg(27)|.message.text="/remark 80 来自管理员"), msg(27)]}' > "$sandbox/messages"
# 第一批结束后模拟断网，确认重复 update_id、非管理员与历史消息均无副作用。
tg_poll && exit 1
assert_config '.notifications.telegram.control.offset == 28 and .ports["80"].remark == "来自管理员"'
[[ $(grep -c 'chat_id=123456' "$sandbox/replies") == 1 ]]
# 取实际下发的按钮数据进行回放，覆盖跨轮询状态、授权、过期和二次确认。
tg_admin=123456; tg_token=123:abc; tg_since=$(jq -r '.notifications.telegram.control.since' "$CONFIG_FILE")
seq_id=28
message() {
    tg_dispatch "$(jq -cn --arg text "$1" --argjson uid "${2:-123456}" '{message:{date:(now|floor),chat:{type:"private",id:$uid},from:{id:$uid,is_bot:false},text:$text}}')" "$((seq_id++))"
}
button() {
    jq -er --arg caption "$1" '.inline_keyboard[][] | select(.text|contains($caption)) | .callback_data' "$sandbox/keyboard"
}
click_data() {
    local payload
    payload=$(jq -cn --arg data "$1" --argjson from "${2:-123456}" --argjson mid "${3:-42}" --argjson chat "${4:-123456}" '
        {callback_query:{id:"abc",from:{is_bot:false,id:$from},message:{message_id:$mid,date:now,chat:{type:"private",id:$chat},from:{id:123}},data:$data}}')
    tg_dispatch "$payload" "$((seq_id++))"
}
click() {
    local data
    data=$(button "$1") || { echo "未找到按钮 $1"; exit 1; }
    [[ $data =~ ^dog:[0-9]+:[0-9]+$ && ${#data} -le 64 ]]
    click_data "$data"
}
message '/delete 80 CONFIRM'
assert_config '.ports["80"] != null'
blocked=$(button 确认执行)
dog_security lock >/dev/null
if tg_configure_control <<< $'1\n123456\ny' >/dev/null; then exit 1; fi
assert_config '.notifications.telegram.control.enabled'
click_data "$blocked"
message '/remark 80 不应生效'
assert_config '.ports["80"].remark != "不应生效"'
dog_security unlock >/dev/null
tg_since=$(jq -r '.notifications.telegram.control.since' "$CONFIG_FILE")
sleep 1
click_data "$blocked"
assert_config '.ports["80"] != null and .notifications.telegram.control.panel == null'
message /start
click '端口列表'
click '80  '
click '备注'
message '网页 测试'
assert_config '.ports["80"].remark == "网页 测试"'
click '限速'
click '20Mbps'
click '配额'
message '200GB'
assert_config '.ports["80"].quota.monthly_limit == "200GB"'
click '清零流量'
confirm=$(button '确认执行')
: > "$sandbox/resets"
click_data "$confirm" 987654
click_data "$confirm" 123456 888
[[ ! -s $sandbox/resets ]]
click_data "$confirm"
click_data "$confirm"
[[ $(grep -c 'reset quota' "$sandbox/resets") == 1 ]]
click '删除监控'
click '取消'
assert_config '.ports["80"] != null'
click '主页'
click '通知设置'
click '关闭推送'
click '15m'
click '开启推送'
assert_config '.notifications.telegram.status_notifications.enabled and .notifications.telegram.status_notifications.interval == "15m"'
grep -q -- '--telegram-poll' "$sandbox/cron"
grep -Fq '*/15 * * * *' "$sandbox/cron"
click '主页'
click '添加监控'
message '443 个人网站'
assert_config '.ports["443"].remark == "个人网站"'
click '备注'
update_config '.notifications.telegram.control.panel.expires = 0'
message '过期消息'
assert_config '.ports["443"].remark == "个人网站"'
message /menu
click '查询端口'
message '443'
click '删除监控'
update_config '.ports["443"].remark = "本地修改"'
click '确认执行'
assert_config '.ports["443"].remark == "本地修改"'
message /menu
update_config 'reduce range(1000;1010) as $i (.; .ports[$i|tostring]={name:"test"})'
click '流量总览'
click '下页'
click '上页'
click '主页'
# 多用户隔离、只读权限、批量授权失败原子性及删除监控后的权限回收。
click '用户管理'
click '➕ 授权'
message '987654 80 443'
assert_config '.notifications.telegram.control.viewers["987654"].ports | sort == ["443","80"]'
message '/grant 555555 00'
message '/grant 555555 443 9999'
message '/grant 123456 443'
assert_config '(.notifications.telegram.control.viewers | keys) == ["987654"]'
message '/grant 555555 443'
# 节点操作只在二次确认时执行，模拟 driver，不读取本机 sing-box 配置。
tg_node_driver() {
    printf '%s\n' "$tg_actor $*" >> "$sandbox/moves"
    if [[ $1 == list ]]; then
        echo '[{"port":"443","protocol":"Socks","address":"::","monitored":true,"paused":false},{"port":"2222","protocol":"TUIC","address":"::","monitored":false,"paused":true}]'
        return
    fi
    if [[ $4 == preview ]]; then printf '%064d\n' 1; else echo '已完成模拟迁移'; fi
}
message '/move 443 12345' 555555
[[ ! -e $sandbox/moves ]]
message '/grantmove 555555 443'
message '/grantmove 987654 443'
assert_config '.notifications.telegram.control.viewers["555555"].editable == ["443"] and .notifications.telegram.control.viewers["987654"].editable == []'
message '/move 443 12345 127.0.0.1' 555555
message '/move 80 12345' 555555
[[ ! -e $sandbox/moves ]]
message '/port 443' 555555
click_data "$(button '修改端口')" 555555 42 555555
message '12345' 555555
confirm_move=$(button '确认迁移')
click_data "$confirm_move" 987654 42 987654
message 'nodeapply 443 12345 - fake' 555555
[[ $(wc -l < "$sandbox/moves") -eq 1 ]]
click_data "$confirm_move" 555555 42 555555
click_data "$confirm_move" 555555 42 555555
[[ $(grep -c '^555555 443 12345 - 0' "$sandbox/moves") == 1 ]]
message '/move 443 23456' 555555
confirm_move=$(button '确认迁移')
message '/revokemove 555555 443'
click_data "$confirm_move" 555555 42 555555
assert_config '.notifications.telegram.control.viewers["555555"].editable==[] and .notifications.telegram.control.viewers["555555"].ports==["443"]'
[[ $(wc -l < "$sandbox/moves") -eq 3 ]]
message '/node 443 11223 192.0.2.2'
click '确认迁移'
grep -q '^123456 443 11223 192.0.2.2 0' "$sandbox/moves"
# 节点管理只允许管理员，文字确认、越权及重放均不能触发执行。
message '/pause 443' 987654
message '/addnode ss 443' 555555
message '/delnode 443' 555555
message '/nodes' 555555
[[ $(wc -l < "$sandbox/moves") -eq 5 ]]
message '/menu'
click '节点管理'
click '443 · Socks'
click '暂停节点'
pause_button=$(button '确认暂停')
click_data "$pause_button" 987654 42 987654
! grep -q 'pause 443 - 0' "$sandbox/moves"
click_data "$pause_button"
click_data "$pause_button"
[[ $(grep -c 'pause 443 - 0' "$sandbox/moves") == 1 ]]
click '节点列表'
click '2222 · TUIC'
click '恢复节点'
click '确认恢复'
grep -q 'resume 2222 - 0' "$sandbox/moves"
message '/delnode 443'
click '取消'
! grep -q 'delete 443 - 0' "$sandbox/moves"
message '/delnode 443 CONFIRM'
! grep -q 'delete 443 - 0' "$sandbox/moves"
message '/nodes'
click '443 · Socks'
click '删除节点'
click '确认删除'
grep -q 'delete 443 - 0' "$sandbox/moves"
click '主页'
click '添加节点'
click 'reality'
message '24443'
click '确认添加'
grep -q 'add 24443 reality 0' "$sandbox/moves"
message '/addnode ss 44444'
click '确认添加'
grep -q 'add 44444 ss 0' "$sandbox/moves"
# 真实设备面板路由，仅用临时目录代替 /etc，拦截 SSH 和 systemd。
tg_device_driver() {
    python3 -B - "$sandbox" "$tg_actor" "$tg_since" "$@" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, 'notifications')
import device
device.DOG = Path(sys.argv[1])
device.pairing.PIN = device.DOG / 'installed.pin'
def fake(device_info, op, args=None, expected='preview'):
    if op == 'info':
        assert device_info['host'] == 'peer.example.org'
        return {'machine':'b'*64}
    if op == 'activate':
        assert device_info['key_id'] == args[0]
        return {'key_id':args[0]}
    assert device_info['host'] == 'example.org'
    if op == 'realm':
        return {'state':'inactive', 'boot':'enabled', 'rules':[dict(id='1',active=False,editable=True,text='8443')], 'endpoints':0}
    if op == 'version':
        return {'text':'流量狗 v1.8.0', 'running':False}
    if op in ('upgrade','edit','stop','install-realm'):
        if op == 'edit':
            assert args == ['1','9443','example.org','443','tcp']
        if expected == 'preview':
            return dict(summary='预览', revision='c'*64)
        assert expected == 'c'*64
        with (device.DOG/'confirmed').open('a') as f:
            f.write(op+'\n')
        return dict(done='已提交')
    assert op == 'create' and args == ['8088', 'example.org', '80', 'tcp']
    if expected == 'preview':
        return dict(summary='测试中转', revision='a'*64)
    assert expected == 'a'*64
    with (device.DOG / 'writes').open('a') as f:
        f.write(op + '\n')
    return dict(done='已生效')
device.call = fake
device.main('panel', *sys.argv[2:])
PY
}
echo '{"hk":{"host":"example.org","binding":"abc"}}' > "$sandbox/devices.json"
message '/adddevice fake peer.example.org' 987654
[[ ! -e $sandbox/devices.d ]]
message '/devices'
click 添加设备
message 'sg peer.example.org 2222'
script=$(jq -er '.inline_keyboard[0][0].copy_text.text' "$sandbox/keyboard")
[[ ${#script} -le 256 && $script == "/usr/local/bin/dog device join "* ]]
token=$(jq -er '.notifications.telegram.control.panel.target' "$CONFIG_FILE")
[[ -f $sandbox/devices.d/$token/identity ]]
! grep -q 'PRIVATE KEY' "$sandbox/replies"
message "DOG1.$token.${script##* }" 987654
jq -e '.sg == null' "$sandbox/devices.json" >/dev/null
message "DOG1.$token.${script##* }"
jq -e '.sg.port == "2222" and .sg.host=="peer.example.org" and .sg.key_id' "$sandbox/devices.json" >/dev/null
message '/adddevice tw peer.example.org'
click '直接添加'
jq -e '.tw.host=="peer.example.org" and .tw.key_id==null' "$sandbox/devices.json" >/dev/null
printf 'v1.9.1 %064d\n' 1 >"$sandbox/installed.pin"
chmod 600 "$sandbox/installed.pin"
message '/adddevice jp peer.example.org'
grep -q '^sendMessage --join-block ' "$sandbox/replies"
grep -q '<pre>bash -ec .*sha256sum -c -.*</pre>' "$sandbox/replies"
jq -e '[.inline_keyboard[][] | .copy_text? // empty] == []' "$sandbox/keyboard" >/dev/null
click '取消接入'
grep -q '^sendMessage -d .*已取消接入' "$sandbox/replies"
rm "$sandbox/installed.pin"
jq -e '.jp==null' "$sandbox/devices.json" >/dev/null
jq 'del(.tw,.sg)' "$sandbox/devices.json" > "$sandbox/old"
mv "$sandbox/old" "$sandbox/devices.json"
message '/devices'
assert_config '.notifications.telegram.control.panel.actions | index("fleet realm hk@abc") != null'
message '/update hk' 987654
message '/realm hk stop' 987654
message '/update hk'
old_upgrade=$(button 确认执行)
message '/version hk'
click_data "$old_upgrade"
[[ ! -f $sandbox/confirmed ]]
click '程序升级'
confirm_upgrade=$(button 确认执行)
click_data "$confirm_upgrade" 987654 42 987654
[[ ! -f $sandbox/confirmed ]]
click_data "$confirm_upgrade"
click_data "$confirm_upgrade"
click '查看进度'
[[ $(grep -c '^upgrade$' "$sandbox/confirmed") == 1 ]]
message '/realm hk install'
click 确认执行
message '/realm hk stop'
click 确认执行
message '/realm hk edit 1 9443 example.org 443 tcp'
click 确认执行
click 查看结果
click '编辑 #1'
message '9443 example.org 443 tcp'
click 确认执行
[[ $(cat "$sandbox/confirmed") == $'upgrade\ninstall-realm\nstop\nedit\nedit' ]]
message '/port'
assert_config '.notifications.telegram.control.panel.pending=="port"'
message '/addnode'
button 'reality' >/dev/null
message '/quota'
assert_config '.notifications.telegram.control.panel.actions|any(.[];startswith("ask quota "))'
message '/realm hk add 8088 example.org 80 tcp'
old=$(button 确认执行)
message /devices
click_data "$old"
[[ ! -e $sandbox/writes ]]
message '/realm hk'
click '添加中转'
message '8088 example.org 80 tcp'
current=$(button 确认执行)
click_data "$current" 987654 42 987654
[[ ! -e $sandbox/writes ]]
click_data "$current"
click_data "$current"
[[ $(grep -c create "$sandbox/writes") == 1 ]]
message '/devices' 987654
message '/realm hk' 987654
message '/devices'
click 移除
click 确认移除
jq -e '. == {}' "$sandbox/devices.json" >/dev/null
message '/users'
admin_data=$(button '987654 ·')
grep -q 'editMessageText' "$sandbox/replies"
: > "$sandbox/replies"
message /id 777777
grep -q 'chat_id=777777.*777777' "$sandbox/replies"
message /status 987654
viewer_data=$(button '80 ·')
click_data "$viewer_data" 987654 42 987654
grep -q '本期流量：42B' "$sandbox/replies"
grep -q '月配额：200GB' "$sandbox/replies"
assert_config '.notifications.telegram.control.panel.actions | index("user 987654 0") != null'
message /list 555555
click_data "$admin_data" 555555 42 555555
click_data "$viewer_data" 555555 42 555555
message '/port 80' 555555
message '/port 00' 987654
message '/delete 80 CONFIRM' 987654
message '/grant 555555 80' 987654
message '/users' 555555
message '/remark 443 越权' 555555
assert_config '.ports["80"] != null and .ports["443"].remark=="本地修改" and .notifications.telegram.control.viewers["555555"].ports==["443"]'
grep -q '无权查看' "$sandbox/replies"
if grep -Eq '网页 测试|本地修改|整机|1009|用户管理|chat_id=123456' "$sandbox/replies"; then exit 1; fi
click_data "$admin_data"
click '收回 · 443'
assert_config '.notifications.telegram.control.viewers["987654"].ports == ["80"]'
message '/grant 987654 443'
message '/revoke 987654 443'
message '/users'
click '555555 ·'
click '移除用户'
click '确认移除'
assert_config '.notifications.telegram.control.viewers["555555"] == null'
message '/status' 987654
viewer_data=$(button '80 ·')
message /menu
click '到期管理'
click '80  '
click '取消限制'
click '删除监控'
click '确认执行'
assert_config '.ports["80"] == null and .notifications.telegram.control.viewers["987654"] == null'
message '/add 80 新客户'
: > "$sandbox/replies"
click_data "$viewer_data" 987654 42 987654
message '/port 80' 987654
[[ ! -s $sandbox/replies ]]
message '/add 9000-9020,9090 测试组'
message '/grant 987654 9090,9000-9020'
message '/port 9001' 987654
grep -q '无权查看' "$sandbox/replies"
message '/port 9090,9000-9020' 987654
grep -q '监控项 9000-9020,9090 · 只读' "$sandbox/replies"
message '/revoke 987654 all'
assert_config '.notifications.telegram.control.viewers == {}'
update_config '.notifications.telegram.chat_id="987654"'
message '/grant 987654 80'
assert_config '.notifications.telegram.control.viewers == {}'
update_config '.notifications.telegram.chat_id="-10"'
grep -q '面板已失效' "$sandbox/answers"
disable_telegram_control
assert_config '.notifications.telegram.control == null and .notifications.telegram.status_notifications.enabled'
if grep -q -- '--telegram-poll' "$sandbox/cron"; then exit 1; fi
source notifications/telegram.sh
dog_destination() { echo '::192.0.2.1:443'; }
(
    curl() {
        local config
        config=$(cat)
        [[ $config == *'parse_mode=HTML'* && $config != *'protect_content=true'* && $config != *'--join-block'* ]] || return 1
        echo '{"ok":true}'
    }
    tg_http https://api.telegram.org 456:secret sendMessage 4 --join-block -d chat_id=1 --data-urlencode 'text=<pre>test</pre>'
) >/dev/null
(
    sleep() { :; }
    curl() {
        local config
        config=$(cat)
        [[ $* != *secret* && $* == *"--proto =https --tlsv1.2"* && $* != *"测试"* ]] || return 1
        [[ $config == 'url = "https://api.telegram.org/bot456:secret/sendMessage"'* &&
           $config == *'protect_content=true'* && $config == *'link_preview_options='* ]] || return 1
        echo '{"ok":true}'
    }
    telegram_configure_bot <<< $'456:secret\n-30\n测试\n\n4'
) >/dev/null 2>&1
assert_config '.notifications.telegram.bot_token == "456:secret" and .notifications.telegram.chat_id == "-30"'
grep -q 'Telegram消息发送成功' "$sandbox/logs/notification.log"
echo 'Telegram 离线回归测试通过'
