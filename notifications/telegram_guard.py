"""Admission control before shell dispatch. The caller holds .telegram.lock."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time


def identify(update, control, bot, now):
    """Only count authentic-looking private messages against an actor's budget."""
    callback = 'callback_query' in update
    if callback and 'message' in update:
        return
    event = update.get('callback_query' if callback else 'message')
    if not isinstance(event, dict):
        return
    sender = event.get('from')
    message = event.get('message') if callback else event
    if not isinstance(sender, dict) or not isinstance(message, dict):
        return
    actor = sender.get('id')
    chat = message.get('chat')
    if (type(actor) is not int or not 0 < actor < 10**16 or sender.get('is_bot') is not False
            or not isinstance(chat, dict) or chat.get('type') != 'private' or chat.get('id') != actor
            or any(k in message for k in ('forward_origin', 'forward_date', 'via_bot', 'sender_chat',
                                           'business_connection_id', 'sender_business_bot'))
            or (not callback and 'edit_date' in message)):
        return
    date = message.get('date')
    if type(date) is not int or not 0 < date <= now + 30:
        return
    if callback:
        author = message.get('from')
        if (not isinstance(author, dict) or author.get('id') != bot or 'inline_message_id' in event
                or type(message.get('message_id')) is not int or message['message_id'] <= 0
                or not isinstance(event.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', event['id'])
                or not isinstance(event.get('data'), str) or not re.fullmatch(r'dog:[0-9]{1,15}:[0-9]{1,2}', event['data'])):
            return
    else:
        text = message.get('text')
        if (date < max(control['since'], now - 180) or not isinstance(text, str) or not 0 < len(text) <= 256
                or re.search(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]', text)):
            return
    uid = str(actor)
    if uid == control['admin_id']:
        return 'admin', uid
    if uid in control.get('viewers', {}):
        return 'viewer', uid
    if not callback and text in ('/start', '/id'):
        return 'guest', uid


def admit(batch, control, bot, now, state):
    # Bounded sliding windows. Unknown senders can't fill the admin bucket
    # or allocate unbounded per-user entries by rotating IDs.
    events = [e for e in state.get('events', []) if now - 60 < e[0] <= now]
    rejected = limited = 0
    result = []
    cursor = control['offset']
    for update in batch:
        index = update['update_id']
        if type(index) is not int or not 0 <= index < 10**15:
            raise ValueError
        if index < cursor:
            continue
        cursor = index + 1
        identity = identify(update, control, bot, now)
        if not identity:
            rejected += 1
            continue
        role, actor = identity
        personal, total = {'guest': (2, 6), 'viewer': (15, 60), 'admin': (60, 60)}[role]
        group = [e for e in events if e[1] == role]
        if len(group) >= total or sum(e[2] == actor for e in group) >= personal:
            limited += 1
            continue
        events.append([now, role, actor])
        result.append((index, update))
    # Commit the cursor once for a run of rejected updates. Never acknowledge
    # a later accepted command until the preceding command has been dispatched.
    if cursor > control['offset'] and (not result or result[-1][0] < cursor - 1):
        result.append((cursor - 1, None))
    state.update(events=events, rejected=state.get('rejected', 0) + rejected,
                 limited=state.get('limited', 0) + limited)
    return result


def main(root):
    response = json.load(sys.stdin)
    batch = response['result']
    if response['ok'] is not True or not isinstance(batch, list) or len(batch) > 20:
        raise ValueError
    if not batch:
        return
    tg = json.loads((root/'config.json').read_bytes())['notifications']['telegram']
    path = root/'.telegram-rate.json'
    state = json.loads(path.read_bytes()) if path.exists() else {}
    rows = admit(batch, tg['control'], int(tg['bot_token'].split(':')[0]), int(time.time()), state)
    with tempfile.NamedTemporaryFile(mode='w', dir=root, delete=False) as tmp:
        try:
            json.dump(state, tmp)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    for index, update in rows:
        print(index, json.dumps(update, ensure_ascii=True) if update else '-', sep='\t')


if __name__ == '__main__':
    try:
        main(Path(sys.argv[1]))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, AttributeError):
        sys.exit(1)
