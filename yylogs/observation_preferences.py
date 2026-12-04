# SPDX-License-Identifier: GPL-3.0-or-later
"""Display preferences, separate from immutable capture evidence."""
from pathlib import Path
import re
from unicodedata import normalize

from yylogs.local_json import atomic_json, read_json


OWN_NAME_WAITING = '等待识别本人'
OWN_NAME_CONFLICT = '本人角色未确认'
OWN_NAME_HELP = '从本次采集的登录角色或副本统计接收者识别本人，不用手动设置。证据不足或有冲突时不显示队友的 Buff。'
CHARACTER_BASES = ('login-avatar', 'dungeon-statistic-recipient')


def character_name(value):
    if (not isinstance(value, str) or len(value) > 160
            or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        return None
    name = normalize('NFC', value.strip())
    return name if name and len(value.encode('utf8')) <= 256 else None


def observed_character_name(value):
    """Read a name from an explicit current-session projection, not a setting."""
    if not isinstance(value, dict) or set(value) != {'name', 'basis'} or value['basis'] not in CHARACTER_BASES:
        return None
    return character_name(value['name'])


def observed_counter_actor(value):
    if (isinstance(value, dict) and set(value) == {'name', 'basis', 'actor'}
            and value['name'] is None and value['basis'] == 'dungeon-statistic-recipient'
            and isinstance(value['actor'], str) and re.fullmatch(r'[a-f0-9]{16}', value['actor'])):
        return value['actor']
    return None


def preference_path(record):
    explicit = record.get('_ui_preferences_path')
    if explicit:
        return Path(explicit)
    folder = Path(record['record_folder']) if record.get('record_folder') else None
    if folder and folder.parent.name == 'battles' and folder.parent.parent.name == 'yylogs_imported':
        return folder.parent.parent.parent / 'ui_preferences.json'
    return None


def preferences(record):
    path = preference_path(record)
    try:
        value = read_json(path) if path else record.get('_observation_preferences', {})
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def save_preference(record, key, value):
    save_preferences(record, {key: value})


def save_preferences(record, updates):
    path = preference_path(record)
    data = read_json(path) if path else record.get('_observation_preferences', {})
    if data is not None and not isinstance(data, dict):
        raise ValueError('界面偏好格式无效')
    data = {**(data or {}), **updates}
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(path, data)
    record['_observation_preferences'] = data


def own_actor(record):
    members = record.get('members', [])
    timeline = record.get('buff_timeline') or {}
    if record.get('capture_backend') == 'packet':
        # Opening an old/imported record must never label a member from the
        # current login, a saved preference, or a generated display label.
        snapshot = timeline.get('packet_snapshot') or {}
        return packet_own_actor(snapshot, (member['id'] for member in members))
    confirmed = timeline.get('own_entity_id')
    if any(member['id'] == confirmed for member in members):
        return confirmed
    local = [member['id'] for member in members if member.get('local')]
    return local[0] if len(local) == 1 else None


def packet_own_actor(snapshot, members):
    role = snapshot.get('local_character')
    actor = observed_counter_actor(role) if (snapshot.get('counter_summary') is True or
                                             snapshot.get('counter_partial') is True) else None
    if actor is not None:
        return actor if actor in members else None
    name = observed_character_name(role)
    names = snapshot.get('names')
    if name is None or not isinstance(names, dict):
        return None
    matches = [actor for actor in members if character_name(names.get(actor)) == name]
    return matches[0] if len(matches) == 1 else None


def observation_members(record):
    own = own_actor(record)
    return sorted(record.get('members', []),
                  key=lambda m: (m['id'] != own, -(m.get('damage') or 0)))
