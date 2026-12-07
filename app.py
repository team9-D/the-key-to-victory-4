from pathlib import Path
import random
import secrets
import string
import threading
import uuid

from flask import Flask, send_file, request
from flask_socketio import SocketIO, emit, join_room, leave_room

app = Flask(__name__)
app.config['SECRET_KEY'] = secrets.token_hex(32)
BASE_DIR = Path(__file__).resolve().parent
socketio = SocketIO(app, async_mode='eventlet')

# Render 使用單一 worker，房間狀態暫存於此程序記憶體。
rooms = {}
rooms_lock = threading.RLock()
PATTERNS = ['樹木', '四葉草', '雲朵', '水滴', '橡實', '花朵', '太陽', '蘑菇', '瓢蟲', '蝸牛殼']


def _new_code():
    while True:
        code = ''.join(secrets.choice(string.digits) for _ in range(6))
        if code not in rooms:
            return code


def _room_error(message):
    emit('room_error', {'error': message})


def _payload(data):
    return data if isinstance(data, dict) else {}


def _read_name_role(data):
    data = _payload(data)
    name = str(data.get('name', '')).strip()[:12]
    try:
        role = int(data.get('role', 0))
    except (TypeError, ValueError):
        role = -1
    if not name:
        return None, None, '請輸入玩家名稱。'
    if role not in range(4):
        return None, None, '角色選擇無效，請重新選擇。'
    return name, role, None


def _find_player(room, player_id):
    return next((p for p in room['players'] if p['id'] == player_id), None)


def _public_snapshot(code, room, player):
    reveal = room['phase'] in ('reveal', 'finished')
    public_players = []
    for p in room['players']:
        data = {
            'id': p['id'], 'name': p['name'], 'role': p['role'],
            'position': p['position'], 'connected': p['connected'],
            'final': None, 'last_score': p.get('last_score', 0),
        }
        rd = room['round_data'].get(p['id'], {})
        if reveal:
            data['final'] = rd.get('final')
        public_players.append(data)
    descriptions = [
        {'player_id': p['id'], 'name': p['name'],
         'description': room['round_data'].get(p['id'], {}).get('description', '')}
        for p in room['players']
        if room['round_data'].get(p['id'], {}).get('description')
    ]
    return {
        'code': code, 'you_id': player['id'], 'host_id': room['host_id'],
        'is_host': player['id'] == room['host_id'],
        'players': public_players, 'started': room['started'],
        'round': room['round'], 'remaining': room['remaining'],
        'phase': room['phase'],
        'active_id': room['players'][room['player_index']]['id'] if room['started'] and room['phase'] not in ('reveal', 'finished') else None,
        'descriptions': descriptions, 'rule': room.get('rule', ''),
        'winners': room.get('winners', []),
    }


def _broadcast(code):
    room = rooms.get(code)
    if not room:
        return
    for player in room['players']:
        if player.get('sid'):
            socketio.emit('room_snapshot', _public_snapshot(code, room, player), to=player['sid'])
            rd = room['round_data'].get(player['id'], {})
            socketio.emit('private_state', {
                'hand': list(player['hand']),
                'choice': rd.get('choice'),
                'decision': rd.get('decision', 'no'),
                'description': rd.get('description', ''),
                'exchange': rd.get('exchange'),
            }, to=player['sid'])


def _start_round(room):
    room['phase'] = 'pick'
    room['player_index'] = 0
    room['round_data'] = {
        p['id']: {'choice': None, 'description': '', 'decision': 'no', 'exchange': None, 'final': None}
        for p in room['players']
    }
    for p in room['players']:
        p['last_score'] = 0


def _resolve_round(room):
    played = [room['round_data'][p['id']]['exchange']
              if room['round_data'][p['id']]['decision'] == 'yes'
              else room['round_data'][p['id']]['choice'] for p in room['players']]
    counts = {card: played.count(card) for card in set(played)}
    max_count = max(counts.values())
    if max_count == len(room['players']):
        scores = [2] * len(room['players'])
        rule = '全員圖案相同：每人前進 2 格'
    elif len(counts) == len(room['players']):
        scores = [3] * len(room['players'])
        rule = '全員圖案相異：每人前進 3 格'
    else:
        scores = [1 if counts[card] == max_count else 0 for card in played]
        rule = '最多相同圖案者：持有者各前進 1 格'
    for p, card, score in zip(room['players'], played, scores):
        rd = room['round_data'][p['id']]
        rd['final'] = card
        p['position'] = min(18, p['position'] + score)
        p['last_score'] = score
        p['hand'] = [c for c in p['hand'] if c != card]
    room['remaining'] -= 1
    room['rule'] = rule
    winners = [p for p in room['players'] if p['position'] >= 18]
    if not winners and room['remaining'] <= 0:
        best = max(p['position'] for p in room['players'])
        winners = [p for p in room['players'] if p['position'] == best]
    room['winners'] = [
        {'name': p['name'], 'role': p['role'], 'position': p['position']}
        for p in winners
    ]
    room['phase'] = 'finished' if winners else 'reveal'


@app.route('/')
def home():
    return send_file(BASE_DIR / 'index.html', mimetype='text/html')


@socketio.on('create_room')
def create_room(data):
    name, role, error = _read_name_role(data)
    if error:
        return _room_error(error)
    with rooms_lock:
        code = _new_code()
        player = {
            'id': uuid.uuid4().hex, 'sid': request.sid,
            'name': name, 'role': max(0, min(3, role)), 'hand': [],
            'position': 0, 'connected': True, 'last_score': 0,
        }
        rooms[code] = {
            'players': [player], 'host_id': player['id'], 'started': False,
            'round': 1, 'remaining': 10, 'phase': 'lobby',
            'player_index': 0, 'round_data': {}, 'winners': [], 'rule': '',
        }
        join_room(code)
        emit('room_created', {'code': code, 'player_id': player['id']})
        _broadcast(code)


@socketio.on('join_room')
def join_game_room(data):
    data = _payload(data)
    code = str(data.get('code', '')).strip()
    name, role, error = _read_name_role(data)
    if error:
        return _room_error(error)
    with rooms_lock:
        room = rooms.get(code)
        if not room:
            return _room_error('找不到這個房間，請確認代碼是否正確。')
        if room['started']:
            return _room_error('這個房間的遊戲已經開始，暫時不能加入。')
        if len(room['players']) >= 4:
            return _room_error('房間已滿，最多只能有 4 位真人玩家。')
        if not name:
            return _room_error('請輸入玩家名稱。')
        if any(p['role'] == role for p in room['players']):
            return _room_error('這個角色已經被選走，請選擇其他角色。')
        player = {
            'id': uuid.uuid4().hex, 'sid': request.sid,
            'name': name, 'role': max(0, min(3, role)), 'hand': [],
            'position': 0, 'connected': True, 'last_score': 0,
        }
        room['players'].append(player)
        join_room(code)
        emit('room_joined', {'code': code, 'player_id': player['id']})
        _broadcast(code)


@socketio.on('reconnect_room')
def reconnect_game_room(data):
    data = _payload(data)
    code, player_id = str(data.get('code', '')).strip(), str(data.get('player_id', '')).strip()
    with rooms_lock:
        room = rooms.get(code)
        player = _find_player(room, player_id) if room else None
        if not player:
            return _room_error('找不到先前的遊戲連線，請重新加入房間。')
        player['sid'] = request.sid
        player['connected'] = True
        join_room(code)
        _broadcast(code)


@socketio.on('start_game')
def start_game(data):
    data = _payload(data)
    code, player_id = str(data.get('code', '')).strip(), str(data.get('player_id', '')).strip()
    with rooms_lock:
        room = rooms.get(code)
        host = _find_player(room, player_id) if room else None
        if not room or room['host_id'] != player_id or not host or host.get('sid') != request.sid:
            return _room_error('只有目前連線中的房主可以開始遊戲。')
        if len(room['players']) < 2:
            return _room_error('至少需要 2 位真人玩家才能開始。')
        if len(room['players']) > 4:
            return _room_error('每個房間最多 4 位真人玩家。')
        if any(not player.get('connected') or not player.get('sid') for player in room['players']):
            return _room_error('有玩家目前連線中斷，請等候對方重新連線後再開始。')
        for player in room['players']:
            player['hand'] = random.sample(PATTERNS, len(PATTERNS))
            player['position'] = 0
        room['started'] = True
        room['round'] = 1
        room['remaining'] = 10
        room['winners'] = []
        _start_round(room)
        _broadcast(code)


@socketio.on('player_action')
def player_action(data):
    data = _payload(data)
    code, player_id = str(data.get('code', '')).strip(), str(data.get('player_id', '')).strip()
    action, value = str(data.get('action', '')), data.get('value')
    with rooms_lock:
        room = rooms.get(code)
        if not room or not room['started']:
            return _room_error('遊戲尚未開始或房間已不存在。')
        actor = _find_player(room, player_id)
        if not actor or actor.get('sid') != request.sid:
            return _room_error('玩家連線驗證失敗，請重新加入房間。')
        if room['phase'] == 'finished':
            return _room_error('本場遊戲已經結束。')
        if action == 'next_round':
            if player_id != room['host_id'] or room['phase'] != 'reveal':
                return _room_error('目前只有房主可以開始下一回合。')
            room['round'] += 1
            _start_round(room)
            _broadcast(code)
            return
        active = room['players'][room['player_index']]
        if active['id'] != player_id:
            return _room_error('還沒輪到你，請等待目前玩家完成操作。')
        rd = room['round_data'][player_id]
        if action == 'pick' and room['phase'] == 'pick':
            if value not in active['hand']:
                return _room_error('這張牌不在你的手牌中。')
            rd['choice'] = value
            room['phase'] = 'describe'
        elif action == 'describe' and room['phase'] == 'describe':
            rd['description'] = str(value or '（未提供描述）')[:240]
            room['phase'] = 'decision'
        elif action == 'decision' and room['phase'] == 'decision':
            rd['decision'] = 'yes' if value == 'yes' and len(active['hand']) > 1 else 'no'
            room['phase'] = 'exchange'
        elif action == 'exchange' and room['phase'] == 'exchange':
            if rd['decision'] == 'yes':
                if value not in active['hand'] or value == rd['choice']:
                    return _room_error('請選擇一張不同於原本選牌的手牌。')
                rd['exchange'] = value
            else:
                rd['exchange'] = None
            room['player_index'] += 1
            if room['player_index'] >= len(room['players']):
                room['player_index'] = 0
                _resolve_round(room)
            else:
                room['phase'] = 'pick'
        else:
            return _room_error('目前階段不接受這個操作，請重新整理遊戲畫面。')
        _broadcast(code)


@socketio.on('leave_room')
def leave_game_room(data):
    data = _payload(data)
    code, player_id = str(data.get('code', '')).strip(), str(data.get('player_id', '')).strip()
    with rooms_lock:
        room = rooms.get(code)
        if not room:
            return
        player = _find_player(room, player_id)
        if not player:
            return
        if player.get('sid') != request.sid:
            return _room_error('玩家連線驗證失敗，無法離開此房間。')

        old_index = room['players'].index(player)
        was_active = (
            room['started']
            and room['phase'] not in ('reveal', 'finished')
            and old_index == room['player_index']
        )
        room['players'].remove(player)
        room['round_data'].pop(player_id, None)

        if not room['players']:
            rooms.pop(code, None)
            return

        if room['host_id'] == player_id:
            room['host_id'] = room['players'][0]['id']

        if room['started'] and room['phase'] not in ('reveal', 'finished'):
            if old_index < room['player_index']:
                room['player_index'] -= 1
            elif was_active and room['player_index'] >= len(room['players']):
                room['player_index'] = 0

        # 若進行中的遊戲只剩一位真人，視為其餘玩家離開後的勝出者。
        if room['started'] and room['phase'] != 'finished' and len(room['players']) == 1:
            winner = room['players'][0]
            room['winners'] = [{
                'name': winner['name'],
                'role': winner['role'],
                'position': winner['position'],
            }]
            room['phase'] = 'finished'

        _broadcast(code)


@socketio.on('disconnect')
def on_disconnect():
    sid = request.sid
    with rooms_lock:
        for code, room in list(rooms.items()):
            for player in room['players']:
                if player.get('sid') == sid:
                    player['connected'] = False
                    player['sid'] = None
                    _broadcast(code)
                    break


if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5000)
