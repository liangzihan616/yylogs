# SPDX-License-Identifier: GPL-3.0-or-later
"""Default names for exported battle bundles."""
from datetime import datetime
from math import inf
from pathlib import Path
import re

from yylogs.dungeon_identity import resolve_dungeon_identity, safe_encounter_filename
from yylogs.local_json import read_json


_PARTY_SIZE = re.compile(r'(?:^|[-·])([1-9]\d?)人(?:$|[-·]|普通|竞速|挑战|自选)')
_RACE_SUFFIX = re.compile(r'(?:[-·]|[0-9]人)(普通竞速|常规竞速|挑战竞速|竞速|挑战)$')
_STANDARD_MULTIPLAYER = re.compile(r'多人-?[^-·]+(?:[-·]\d+(?:级|季))?')


def _dungeon_mode(catalog, name, size):
    race = _RACE_SUFFIX.search(name)
    if race:
        # Older entries use bare 竞速 for normal and bare 挑战 for challenge race.
        return '挑战竞速' if race[1].startswith('挑战') else '普通竞速'
    if (name.startswith('普通·') or (size and size.end() == len(name) and name.endswith('人'))
            or catalog.get('level_name') or _STANDARD_MULTIPLAYER.fullmatch(name)):
        return '普通副本'
    return '副本（模式未识别）'


def battle_export_filename(record):
    source = record.get('record_folder') or record.get('capture_folder')
    folder = Path(source) if source else None
    saved_at = record.get('saved_at') or record.get('record_saved_at')
    if isinstance(saved_at, str):
        try:
            saved = datetime.fromisoformat(saved_at.replace('Z', '+00:00'))
        except ValueError:
            saved = None
    else:
        saved = None
    if saved is None and folder is not None:
        manifest = folder / 'manifest.json'
        try:
            saved = datetime.fromtimestamp(manifest.stat().st_mtime).astimezone()
        except OSError:
            try:
                capture_state = read_json(folder / 'capture_state.json') or {}
                finished_at = capture_state.get('finished_at')
                saved = datetime.fromisoformat(finished_at.replace('Z', '+00:00')) if finished_at else None
            except (OSError, ValueError, TypeError, AttributeError):
                saved = None
    if saved is None and folder is not None:
        try:
            saved = datetime.fromtimestamp(folder.stat().st_mtime).astimezone()
        except OSError:
            pass
    if saved is not None and saved.tzinfo is not None:
        saved = saved.astimezone()

    sid = record.get('dungeon_sid')
    catalog = resolve_dungeon_identity(sid)
    catalog_name = catalog.get('catalog_name') or ''
    size = _PARTY_SIZE.search(catalog_name)
    count = int(size[1]) if size else record.get('member_count')
    if type(count) is not int or count <= 0:
        members = record.get('members')
        count = len(members) if isinstance(members, list) and members else None
    if sid == -1:
        party = '木桩'
    else:
        mode = _dungeon_mode(catalog, catalog_name, size)
        party = f'{count}人{mode}' if count else f'人数未识别·{mode}'

    encounter = record.get('encounter')
    boss = record.get('boss_name') or (encounter.get('boss_name') if isinstance(encounter, dict) else None)
    boss = boss or catalog.get('boss_name') or 'Boss未识别'
    duration = record.get('duration')
    if type(duration) in (int, float) and 0 < duration < inf:
        seconds = f'{duration:.1f}'.rstrip('0').rstrip('.')
        duration_name = f'{seconds}秒'
    else:
        duration_name = '时长未识别'
    return '_'.join((
        safe_encounter_filename(party),
        safe_encounter_filename(boss),
        saved.strftime('%Y%m%d_%H%M%S') if saved is not None else '保存时间未识别',
        duration_name,
    )) + '.yylogs'
