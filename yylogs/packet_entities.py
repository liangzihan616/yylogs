# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-encounter NPC views; selection never rewrites captured evidence."""
from collections import Counter, defaultdict
from functools import lru_cache


@lru_cache(maxsize=1)
def _template_names():
    from yylogs.runtime_scope import dungeon_catalog
    names = defaultdict(set)
    for dungeon in dungeon_catalog().values():
        for boss in dungeon.get('boss_names', []):
            if type(boss.get('boss_no')) is int and boss.get('name'):
                names[boss['boss_no']].add(boss['name'])
    return {template: next(iter(values)) for template, values in names.items() if len(values) == 1}


def entity_observations(context, events, lower, upper, start, names, *, terminal=lambda row: False):
    from yylogs.packet_records import _identity, number, timestamp, _boss_qi_rows
    metadata, grouped, seeds, health = {}, defaultdict(list), {}, defaultdict(list)

    def identify(row):
        actor = row.get('actorHash')
        if _identity(actor) and row.get('entityClass') == 'Npc':
            previous = metadata.get(actor, {})
            template = row.get('npcTemplateNo')
            metadata[actor] = {'id': actor, 'template_no': template
                               if type(template) is int and template > 0 else previous.get('template_no'),
                               'name': names.get(actor) or previous.get('name')}

    for row in context.get('npcs') or []:
        identify(row)
    for row in events:
        when = timestamp(row['observedAt'])
        if when > upper:
            break
        if when == upper and not terminal(row):
            continue
        kind = row.get('kind')
        if kind == 'encounter-identity' and when >= lower:
            for npc in row.get('npcs') or []:
                identify(npc)
        actor = row.get('actorHash') if kind == 'npc-health' else row.get('targetActorHash')
        if kind not in ('npc-health', 'target-qi-state') or not _identity(actor):
            continue
        grouped[actor].append(row)
        if kind != 'npc-health':
            continue
        if when >= lower or actor in metadata:
            identify({**row, 'entityClass': 'Npc'})
        hp, maximum = row.get('currentHp'), row.get('maxHp')
        valid = (row.get('available') is True and number(hp) and number(maximum)
                 and maximum > 0 and hp <= maximum)
        sample = {'timestamp': row['observedAt'], 'hp': hp if valid else None,
                  'hp_max': maximum if valid else None, 'gap': not valid, 'state': True}
        if when < lower:
            seeds[actor] = sample
        else:
            health[actor].append(sample)
    output = []
    for actor, meta in metadata.items():
        hp = health[actor]
        if actor in seeds and not seeds[actor]['gap']:
            hp.insert(0, {**seeds[actor], 'timestamp': start})
        output.append({**meta, 'hp': hp,
                       'qi': _boss_qi_rows(grouped[actor], {actor}, lower, upper)})
    return output


def entity_options(snapshot, *, infer=True):
    from yylogs.runtime_scope import dungeon_catalog
    configured = dungeon_catalog().get(str(snapshot.get('dungeon_sid')), {}).get('boss_names', [])
    expected = [boss for boss in configured if boss.get('boss_id') == snapshot.get('npc_no')] or configured
    boss_names = {boss['name'] for boss in expected if boss.get('name')}
    boss_templates = {boss['boss_no'] for boss in expected if type(boss.get('boss_no')) is int}
    ranked = []
    verified = set(snapshot.get('boss_candidate_ids', []))
    inferred = primary_buff_target(snapshot) if infer and not verified else None
    entities = list(snapshot.get('entities', []))
    if inferred and not any(entity['id'] == inferred for entity in entities):
        entities.append({'id': inferred, 'hp': [], 'qi': []})
    for entity in entities:
        name = entity.get('name') or _template_names().get(entity.get('template_no'))
        named_boss = (entity.get('template_no') in boss_templates
                      or bool(name and name in boss_names))
        is_inferred = entity['id'] == inferred and not named_boss
        if is_inferred:
            from yylogs.dungeon_identity import resolve_dungeon_identity
            identity = resolve_dungeon_identity(snapshot.get('dungeon_sid'), boss_group_id=snapshot.get('npc_no'))
            name = f"{identity['boss_name'] or '主要交战目标'}（推定目标）"
        option = {'id': entity['id'], 'name': name, 'is_boss': named_boss, 'is_inferred': is_inferred,
                  'template_no': entity.get('template_no'),
                  'hp_count': sum(not row.get('gap') for row in entity['hp']),
                  'qi_count': sum(not row.get('gap') for row in entity['qi'])}
        ranked.append((0 if named_boss else 1 if entity['id'] in verified else 2 if is_inferred else 3, option))
    return [option for _, option in sorted(
        ranked, key=lambda item: (item[0],
                                  -(item[1]['hp_count'] + item[1]['qi_count']),
                                  -item[1]['hp_count'], -item[1]['qi_count'], item[1]['id']))]


def primary_buff_target(snapshot):
    """Find the party's dominant Debuff recipient for display only."""
    from yylogs.damage_kinds import event_kind
    from yylogs.dungeon_identity import resolve_dungeon_identity
    if not snapshot.get('buffs') or not snapshot.get('hits') or not snapshot.get('npc_no'):
        return None
    if not resolve_dungeon_identity(snapshot.get('dungeon_sid'), boss_group_id=snapshot['npc_no'])['boss_name']:
        return None
    roster = {row['id'] for row in snapshot.get('actors', [])}
    damage, counts = Counter(), Counter()
    for hit in snapshot['hits']:
        actor, target = hit['source'], hit.get('target')
        if (actor in roster and target and target not in roster and hit['amount'] > 0
                and event_kind({'calcpoint_id': hit.get('calcpoint')})[0] == 'damage'):
            damage[target] += hit['amount']
            counts[target] += 1
    leading = damage.most_common(2)
    if not leading:
        return None
    actor, amount = leading[0]
    if counts[actor] < 3 or amount * 2 <= damage.total() or (len(leading) > 1 and amount < 2 * leading[1][1]):
        return None
    if any(row.get('targetActorHash') == actor and row.get('sourceActorHash') in roster
           and row.get('kind') in ('apply_candidate', 'update', 'snapshot') for row in snapshot['buffs']):
        return actor


def select_entity(snapshot, actor=None, *, options=None, infer=True):
    if options is None:
        options = entity_options(snapshot, infer=infer)
    if not options:
        return snapshot
    if actor is None:
        actor = options[0]['id']
    selected = next((row for row in snapshot['entities'] if row['id'] == actor), None)
    if selected is None and any(row['id'] == actor for row in options):
        # A wire hit/Buff target can be visible without its AOI resource entity.
        selected = {'hp': [], 'qi': []}
    if selected is None:
        raise ValueError('请选择本场采集到的实体')
    return {**snapshot, 'boss_ids': [actor], 'hp': selected['hp'], 'qi': selected['qi']}


def preferred_entity(record):
    from yylogs.observation_preferences import preferences
    choices = preferences(record).get('boss_entity_by_record', {})
    return choices.get(record.get('source_sha256')) if isinstance(choices, dict) else None


def remember_entity(record, actor):
    from yylogs.observation_preferences import preferences, save_preference
    if actor is not None and actor not in {row['id'] for row in record.get('boss_entity_options', [])}:
        raise ValueError('请选择本场采集到的实体')
    previous = preferences(record).get('boss_entity_by_record', {})
    choices = dict(previous) if isinstance(previous, dict) else {}
    choices[record['source_sha256']] = actor
    save_preference(record, 'boss_entity_by_record', choices)
