# SPDX-License-Identifier: GPL-3.0-or-later
"""Place conserved settlement residuals in receive windows, not synthetic hits."""
from collections import defaultdict
from decimal import Decimal

from yylogs.packet_records import timestamp
from yylogs.rdps_gaps import classify_settlement_windows, reconstruct_windows, _unique_window_subset

MAX_WINDOW_MS = 2000
CENT = Decimal('0.01')


def _maximum_matched_windows(snapshot, windows, duration, missing):
    """Place one partial counter gap when it exactly matches a settlement maximum."""
    if len(snapshot.get('boss_ids') or ()) != 1:
        return {}
    from yylogs.rdps_model import policy
    settlement_ids = set((policy() or {}).get('settlement_skill_ids', ()))
    if not settlement_ids:
        return {}
    boss_id = snapshot['boss_ids'][0]
    placed = {}
    for actor, skills in missing.items():
        if len(skills) != 1 or skills[0]['skill_id'] not in settlement_ids:
            continue
        skill = skills[0]
        detail = snapshot.get('details', {}).get(actor, {})
        maximum = (detail.get('maxima') or {}).get(str(skill['skill_id']))
        count = (detail.get('counts') or {}).get(str(skill['skill_id']))
        if type(maximum) not in (int, float) or maximum <= 0 or type(count) is not int or count < 1:
            continue
        maximum = Decimal(str(maximum))
        tolerance = max(CENT, maximum * Decimal('1e-12'))
        if maximum > skill['damage']:
            continue
        matches = [row for row in windows
                   if row['actor'] == actor and row.get('from') is not None
                   and row.get('target') == boss_id
                   and 0 <= row['from'][0] < row['to'][0] <= duration
                   and 0 < row['to'][0] - row['from'][0] <= MAX_WINDOW_MS
                   and abs(Decimal(str(row['amount'])) - maximum) <= tolerance
                   and Decimal(str(row['amount'])) <= skill['damage']]
        if len(matches) != 1:
            continue
        row = matches[0]
        amount = Decimal(str(row['amount']))
        placed[actor] = [{**skill, 'damage': amount,
            'start_ms': row['from'][0], 'end_ms': row['to'][0],
            'timing_basis': 'counter-window-matched-settlement-maximum'}]
    return placed


def _terminal_trigger(actions, observed, actor, boss, rows, first, last, origin, duration):
    """Require a repeated hit pattern plus a matching cast to time the final balance."""
    positions = defaultdict(set)
    for at, amount, hit in observed:
        skill, point = hit.get('skill_id'), hit.get('calcpoint_id')
        if (first < at and amount > 0 and hit.get('receiver_entity_id') == boss
                and type(skill) is int and skill > 0 and type(point) is int and point > 0):
            positions[skill, point].add(at)
    triggers = set()
    for (skill, _), positions_for_point in positions.items():
        if len(positions_for_point) != len(rows) + 1:
            continue
        *anchors, tail = sorted(positions_for_point)
        if not last < tail or tail[0] >= duration or not all(
                row['from'] < anchor <= row['to'] for row, anchor in zip(rows, anchors)):
            continue
        casts = set()
        for action in actions:
            if (action.get('sourceActorHash') != actor or action.get('targetActorHash') != boss
                    or action.get('rawSkillId') != skill or action.get('actionKind') != 'cast'
                    or action.get('initial')):
                continue
            at = (timestamp(action['observedAt']) - origin, action.get('transportRecordOrdinal') or 0)
            if (at[0] >= max(rows[-1]['to'][0], tail[0] - MAX_WINDOW_MS) and at <= tail):
                casts.add(at)
        if len(casts) == 1:
            triggers.add(tail)
    return len(triggers) == 1


def _reconcile_repeated_windows(snapshot, statistics, windows, hits, origin, duration, missing):
    """Separate the opening counter balance from uniquely timed settlement damage."""
    if snapshot.get('duration_basis') != 'server_battle_timer' or len(snapshot.get('boss_ids') or ()) != 1:
        return {}
    boss = snapshot['boss_ids'][0]
    totals = {row['id']: row.get('damage') for row in snapshot['actors']}
    counters_by_actor, hits_by_actor, windows_by_actor = (defaultdict(list) for _ in range(3))
    for stat in statistics:
        at = (timestamp(stat['observedAt']) - origin, stat.get('transportRecordOrdinal') or 0)
        for row in stat['actors']:
            if row['id'] in missing:
                counters_by_actor[row['id']].append((at, Decimal(str(row['damage']))))
    for row, amount in hits:
        at = (row['observed_unix_ms'] - origin, row.get('transportRecordOrdinal') or 0)
        hits_by_actor[row['fromer_id']].append((at, Decimal(str(amount)), row))
    for row in windows:
        if row['from'] is not None:
            windows_by_actor[row['actor']].append(row)
    placed = {}
    for actor, skills in missing.items():
        detail = snapshot['details'][actor]
        counters = counters_by_actor[actor]
        rows = sorted(windows_by_actor[actor], key=lambda row: row['from'])
        if not counters or not rows or totals.get(actor) != detail['damage']:
            continue
        first, baseline = min(counters)
        last, last_total = max(counters)
        observed = hits_by_actor[actor]
        final = Decimal(str(detail['damage']))
        budget = sum(skill['damage'] for skill in skills)
        opening_gap = baseline - sum(amount for at, amount, _ in observed if at <= first)
        ordinary_gap = final - sum(amount for _, amount, _ in observed) - budget
        if opening_gap < -CENT or abs(opening_gap - ordinary_gap) > CENT:
            continue
        parts = [Decimal(str(row['amount'])) for row in rows]
        remainder = budget - sum(parts)
        terminal = final - last_total - sum(amount for at, amount, _ in observed if at > last)
        if remainder < -CENT or abs(terminal - remainder) > CENT:
            continue

        has_tail = remainder > CENT
        if has_tail and len(skills) != 1:
            continue
        candidates = parts + ([remainder] if has_tail else [])
        selections, used = [], set()
        for skill in skills:
            key = str(skill['skill_id'])
            count = (detail.get('counts') or {}).get(key)
            maximum = (detail.get('maxima') or {}).get(key)
            if (type(count) is not int or count < 1 or type(maximum) not in (int, float)
                    or maximum <= 0
                    or abs(skill['damage'] - Decimal(str(detail['skills'][key]))) > CENT):
                break
            indices = (set(range(len(candidates))) if len(skills) == 1 else
                       _unique_window_subset([float(n) for n in candidates], float(skill['damage']), float(CENT)))
            if not indices or len(indices) != count or used & indices:
                break
            ordered = sorted(indices)
            values = [candidates[i] for i in ordered]
            if abs(max(values) - Decimal(str(maximum))) > CENT:
                break
            adjustment = skill['damage'] - sum(values)
            if abs(adjustment) > CENT:
                break
            values[values.index(max(values))] += adjustment
            for i, amount in zip(ordered, values):
                if i == len(rows):
                    if (0 < duration - last[0] <= MAX_WINDOW_MS
                            and _terminal_trigger(snapshot.get('actions', ()), observed, actor,
                                                  boss, rows, first, last, origin, duration)):
                        selections.append({**skill, 'damage': amount, 'start_ms': last[0], 'end_ms': duration,
                                           'timing_basis': 'final-counter-matched-settlement-trigger'})
                    continue
                row = rows[i]
                start, end = row['from'][0], row['to'][0]
                if (row.get('target') == boss and 0 <= start < end <= duration
                        and end - start <= MAX_WINDOW_MS):
                    selections.append({**skill, 'damage': amount, 'start_ms': start, 'end_ms': end,
                                       'timing_basis': 'counter-window-matched-settlement-budget'})
            used.update(indices)
        else:
            if selections and len(used) == len(candidates):
                placed[actor] = sorted(selections, key=lambda row: row['start_ms'])
    return placed


def estimate_settlement_windows(snapshot, damage_rows, origin, duration, missing):
    statistics = snapshot.get('rd_statistics')
    if snapshot.get('partial') or not statistics or not missing:
        return {}
    hits = [(row, row['damage']) for row in damage_rows if row['fromer_id'] in missing]
    details = {actor: snapshot['details'][actor] for actor in missing}
    final_totals = {actor: row['damage'] for actor, row in details.items()}
    # A finalized battle and agreeing actor totals let the chart reconcile the
    # missing amount without inventing a time window for the final remainder.
    untimed_final_actors = {
        row['id'] for row in snapshot['actors']
        if len(missing.get(row['id'], ())) == 1 and row.get('damage') == final_totals[row['id']]
    } if snapshot.get('duration_basis') == 'server_battle_timer' else ()
    windows, _ = reconstruct_windows(statistics, hits, origin, missing,
        final_totals=final_totals, untimed_final_actors=untimed_final_actors)
    windows = [row for row in windows if row['from'] is not None
               or 0 < duration - row['last_counter_ms'] <= MAX_WINDOW_MS]
    candidates = defaultdict(list)
    for row in classify_settlement_windows(windows, hits, details):
        if row['settlement_skill_ids']:
            candidates[row['actor']].append(row)

    placed = {}
    for actor, rows in candidates.items():
        skills = missing[actor]
        allowed = {sid for row in rows for sid in row['settlement_skill_ids']}
        if {skill['skill_id'] for skill in skills} != allowed:
            continue
        amounts = [row['amount'] for row in rows]
        used, selections = set(), []
        for skill in skills:
            budget = skill['damage']
            tolerance = max(Decimal('0.01'), budget * Decimal('1e-12'))
            selected = (set(range(len(rows))) if len(skills) == 1 else
                        _unique_window_subset(amounts, float(budget), float(tolerance)))
            if not selected or used & selected:
                break
            indices = sorted(selected)
            parts = [Decimal(str(amounts[i])) for i in indices]
            delta = budget - sum(parts)
            if abs(delta) > tolerance:
                break
            # Prefer putting round-off in the unseen balance if present.
            balance = next((j for j, i in enumerate(indices) if rows[i]['from'] is None), None)
            correction = max(range(len(parts)), key=parts.__getitem__) if balance is None else balance
            parts[correction] += delta
            if parts[correction] <= 0:
                break
            for i, amount in zip(indices, parts):
                if rows[i]['from'] is None:
                    continue
                start, end = rows[i]['from'][0], rows[i]['to'][0]
                if 0 <= start < end <= duration and end - start <= MAX_WINDOW_MS:
                    selections.append({**skill, 'damage': amount, 'start_ms': start, 'end_ms': end})
            used.update(selected)
        else:
            if selections and len(used) == len(rows):
                placed[actor] = sorted(selections, key=lambda row: row['start_ms'])
    for actor, rows in _reconcile_repeated_windows(snapshot, statistics, windows, hits,
                                                  origin, duration, missing).items():
        if sum(row['damage'] for row in rows) > sum(row['damage'] for row in placed.get(actor, ())):
            placed[actor] = rows
    for actor, rows in _maximum_matched_windows(snapshot, windows, duration, missing).items():
        if actor not in placed:
            placed[actor] = rows
    return placed
