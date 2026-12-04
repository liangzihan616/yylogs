# SPDX-License-Identifier: GPL-3.0-or-later
"""Read bounded display evidence from saved battle records."""
import hashlib
import json
from pathlib import Path
from stat import IO_REPARSE_TAG_MOUNT_POINT, S_ISLNK

from yylogs.packet_limits import MAX_BATTLE_MS
from yylogs.observation_preferences import OWN_NAME_CONFLICT, OWN_NAME_WAITING

SCHEMA = 'yylogs.overlay-diagnostics/1'
JOURNAL = 'overlay-state.jsonl'
MAX_SAMPLES = 512
MAX_BYTES = 512 * 1024
MAX_LINE = 8192
MAX_IDS = 64
MAX_BUFF_ID = (1 << 53) - 1
HEARTBEAT_MS = 10000

WINDOW_STATES = ('visible', 'hidden', 'minimized', 'not_created')
DPS_LABELS = ('等待战斗数据', '等待队员伤害数据', '实时 DPS', '实时 DPS · 估算计时', '数据暂停', '本场结束',
              '本场已保存，等待下一场战斗', '本场数据暂存中，等待战斗状态', '连接恢复中，暂存上一场数据',
              '已离场，未收到结算', '已保存部分记录，未收到结算', '已收到计数，等待识别开战',
              '实时伤害 · 开战时间未确认')
SERVICE_STATES = {
    '采集已就绪': 'ready', '采集启动中': 'starting',
    '正在校验会话': 'validating', '正在校验游戏连接': 'validating',
    '正在初始化 KCP 游戏连接': 'validating', '正在恢复采集': 'recovering',
    '等待采集恢复': 'recovering', '无法采集': 'unsupported',
}
SERVICE_CODES = frozenset(SERVICE_STATES.values()) | {'unknown'}
BUFF_LABELS = ('未采集', '正在停止采集', '等待采集就绪', '等待采集恢复', '等待 Buff 数据',
               'Buff 数据暂不可用', OWN_NAME_CONFLICT, OWN_NAME_WAITING, '暂无生效 Buff',
               '等待 Boss 数据', '等待识别 Boss', 'Boss 数据暂不可用', '暂无生效 Debuff',
               '暂无生效效果', '未选择 Buff', '实时观测', '实时观测 · 仅本人', '实时观测 · Boss')
BUFF_IDS = ('watch_self', 'watch_boss', 'seen_any', 'seen_self', 'seen_boss', 'shown_self', 'shown_boss')
BUFF_FIELDS = {'window', 'label', 'snapshot', 'before_pull', 'own_identity', 'boss_target',
               'selection_pending', *BUFF_IDS}


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode('utf8')


def _sample_ok(row, previous, end):
    if (not isinstance(row, dict) or set(row) != {'at_ms', 'capture', 'service', 'dps', 'buff'}
            or type(row['at_ms']) is not int or not previous < row['at_ms'] < end
            or row['capture'] not in ('preparing', 'recording')
            or not isinstance(row['service'], str) or row['service'] not in SERVICE_CODES):
        return False
    dps, buff = row['dps'], row['buff']
    return (isinstance(dps, dict) and set(dps) == {'window', 'label', 'rows', 'counters', 'clock', 'reason'}
            and dps['window'] in WINDOW_STATES[:3] and dps['label'] in (*DPS_LABELS, None)
            and type(dps['rows']) is int and 0 <= dps['rows'] <= 500
            and dps['counters'] in ('this_battle', 'other_or_held', 'none')
            and dps['clock'] in ('matching', 'missing', 'different')
            and dps['reason'] in ('unavailable', 'scene_changed', 'scene_absent', 'clock_missing',
                                  'clock_mismatch', 'invalid_counters', 'no_party', 'data', 'saved', 'counter_timer')
            and isinstance(buff, dict) and set(buff) == BUFF_FIELDS
            and buff['window'] in WINDOW_STATES and buff['label'] in (*BUFF_LABELS, None)
            and buff['snapshot'] in ('not_polled', 'not_ready', 'recovering', 'missing',
                                     'invalid', 'stale', 'waiting', 'fresh', 'different_session')
            and (buff['before_pull'] is None or type(buff['before_pull']) is bool)
            and buff['own_identity'] in ('unknown', 'missing', 'conflict', 'manual', 'automatic')
            and buff['boss_target'] in ('unknown', 'not_watched', 'missing', 'identified')
            and type(buff['selection_pending']) is bool
            and all(isinstance(buff[key], list) and len(buff[key]) <= MAX_IDS
                    and all(type(no) is int and 0 < no <= MAX_BUFF_ID for no in buff[key])
                    and buff[key] == sorted(set(buff[key])) for key in BUFF_IDS))


def validate_overlay_diagnostics(value, end_ms):
    if (not isinstance(value, dict) or set(value) != {'schema', 'samples', 'limit_reached'}
            or value['schema'] != SCHEMA or type(value['limit_reached']) is not bool
            or not isinstance(value['samples'], list) or not 0 < len(value['samples']) <= MAX_SAMPLES):
        raise ValueError('悬浮窗诊断格式无效')
    previous = -1
    for row in value['samples']:
        if not _sample_ok(row, previous, end_ms):
            raise ValueError('悬浮窗诊断采样无效')
        previous = row['at_ms']
    if len(_encode(value)) > MAX_BYTES:
        raise ValueError('悬浮窗诊断超过大小限制')
    return value


def _battle_id(session, start):
    # Same identity as the decoder's BattleArchive, never a UI/DPS fallback key.
    return hashlib.sha256(f'{session}:{start}'.encode('utf8')).hexdigest()[:20]


def _unlinked(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True  # A new journal is opened with exclusive creation.
    return not S_ISLNK(info.st_mode) and getattr(info, 'st_reparse_tag', 0) != IO_REPARSE_TAG_MOUNT_POINT


def _read_journal(path, header):
    if not _unlinked(path) or not path.is_file():
        raise ValueError('无效的悬浮窗诊断路径')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    size = len(raw)
    if size > MAX_BYTES:
        raise ValueError('悬浮窗诊断文件过大')
    # A checkpoint can run during an append. Ignore only an unfinished tail.
    *lines, tail = raw.split(b'\n')
    if (not lines or len(lines) > MAX_SAMPLES + 1 or any(len(line) >= MAX_LINE for line in lines)
            or json.loads(lines[0]) != header):
        raise ValueError('悬浮窗诊断场次不匹配')
    rows = []
    previous = -1
    for line in lines[1:]:
        row = json.loads(line)
        if not _sample_ok(row, previous, MAX_BATTLE_MS + 1):
            raise ValueError('悬浮窗诊断采样无效')
        rows.append(row)
        previous = row['at_ms']
    return rows, size, bool(tail)


def _attach_overlay_diagnostics(snapshot, battle_path):
    """Only attach evidence for this exact decoder battle and receive window."""
    try:
        from yylogs.packet_records import timestamp
        battle_path = Path(battle_path)
        session, start = snapshot['session'], snapshot['start']
        if battle_path.parent.name != snapshot['battle_id'] or snapshot['battle_id'] != _battle_id(session, start):
            return snapshot
        header = {'schema': SCHEMA, 'session': session, 'start': start}
        rows, size, _ = _read_journal(battle_path.with_name(JOURNAL), header)
        end = timestamp(snapshot['end']) - timestamp(start)
        kept = [row for row in rows if row['at_ms'] < end]
        if kept:
            value = {'schema': SCHEMA, 'samples': kept,
                     'limit_reached': len(rows) == MAX_SAMPLES or size > MAX_BYTES - MAX_LINE}
            return {**snapshot, 'overlay_diagnostics': validate_overlay_diagnostics(value, end)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        pass  # Display evidence is optional, including on old capture sessions.
    return snapshot


def encode_packet_snapshot(snapshot, battle_path):
    from yylogs.battle_records import MAX_FILE
    enriched = _attach_overlay_diagnostics(snapshot, battle_path)
    raw = json.dumps(enriched, ensure_ascii=False, allow_nan=False).encode('utf8')
    if enriched is not snapshot and len(raw) > MAX_FILE:
        # Optional evidence must not make an otherwise loadable battle too big.
        return json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode('utf8')
    return raw
