# SPDX-License-Identifier: GPL-3.0-or-later
"""Saved-record treatment rankings for the observed start-to-threshold window."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal
from itertools import accumulate

from yylogs.damage_kinds import event_kind
from yylogs.member_status import blood_sacrifice_segments, finite, observed_blood_segments
from yylogs.packet_records import timestamp


def _ordinal(value, fallback):
    return value if type(value) is int and value >= 0 else fallback


def _applications(timeline, actor, origin, duration, packet, cancelled):
    # Legacy replicated/display tracks can be two observations of one Buff.
    # Packet applications have their own lifetimes, even when they overlap.
    observe = observed_blood_segments if packet else blood_sacrifice_segments
    groups = {}
    for i, span in enumerate(observe(timeline, actor, origin, duration)):
        if i % 256 == 0 and cancelled():
            raise InterruptedError()
        generation = span.get('blood_application')
        key = ('application', generation) if packet and type(generation) is int else ('segment', i)
        row = groups.setdefault(key, {
            'actor': actor, 'start_ms': span['start_ms'], 'end_ms': span['end_ms'],
            'name': span['name'] if span['name'] not in ('None', '') else '血祭',
            'qualified_ms': None, 'qualified_record': None,
            'applied_ms': span.get('blood_start_ms'), 'applied_record': span.get('blood_start_record'),
            'start_observed': span.get('blood_start_observed') is True, 'healers': (),
        })
        row['start_ms'] = min(row['start_ms'], span['start_ms'])
        row['end_ms'] = max(row['end_ms'], span['end_ms'])
        qualified = span.get('healing_qualified_ms')
        if (packet and span['channel'] == 'packet_self' and span['buff_no'] == 1870156
                and finite(qualified) and qualified <= span['end_ms']
                and (row['qualified_ms'] is None or qualified < row['qualified_ms'])):
            row['qualified_ms'] = qualified
            row['qualified_record'] = span.get('healing_qualified_record')
    for row in groups.values():
        applied, qualified = row['applied_ms'], row['qualified_ms']
        row['start_observed'] = (row['start_observed'] and finite(applied)
                                 and 0 <= applied <= row['start_ms'])
        if qualified is None:
            row['ranking_state'] = 'unqualified'
        elif not row['start_observed'] or applied > qualified:
            row['ranking_state'] = 'missing_start'
        else:
            row['ranking_state'] = 'no_heals'
    return sorted(groups.values(), key=lambda row: (row['start_ms'], row['end_ms']))


def _heal_index(hits, recipients, party, origin, cancelled):
    """Index accepted party-to-party heals, not per-second averages or totals."""
    grouped = defaultdict(lambda: defaultdict(list))
    for i, hit in enumerate(hits):
        if i % 256 == 0 and cancelled():
            raise InterruptedError()
        actor, recipient, amount = hit.get('source'), hit.get('target'), hit.get('amount')
        if (not isinstance(recipient, str) or recipient not in recipients or actor not in party
                or not finite(amount) or amount <= 0
                or event_kind({'calcpoint_id': hit.get('calcpoint')})[0] != 'healing'):
            continue
        elapsed = timestamp(hit['time']) - origin
        order = _ordinal(hit.get('transportRecordOrdinal'), -1)
        grouped[recipient][(actor, order >= 0)].append(((elapsed, order), Decimal(str(amount))))
    indexed = {}
    for recipient, sources in grouped.items():
        indexed[recipient] = []
        for (actor, ordered), events in sources.items():
            if cancelled():
                raise InterruptedError()
            events.sort(key=lambda event: event[0])
            indexed[recipient].append((actor, ordered, [key for key, _ in events],
                list(accumulate((amount for _, amount in events), initial=Decimal(0)))))
    return indexed


def _healers_in_window(sources, row):
    totals = defaultdict(Decimal)
    for actor, ordered, points, cumulative in sources:
        # Include the boundary timestamps. Where both events carry an ordinal,
        # exclude heals observed before application or after success at that ms.
        first_order = _ordinal(row['applied_record'], -1) if ordered else -1
        last_order = _ordinal(row['qualified_record'], float('inf')) if ordered else -1
        start = bisect_left(points, (row['applied_ms'], first_order))
        stop = bisect_right(points, (row['qualified_ms'], last_order))
        if stop > start:
            totals[actor] += cumulative[stop] - cumulative[start]
    return tuple(sorted(totals.items(), key=lambda heal: (-heal[1], heal[0])))


def prepare_blood_applications(record, cancelled=lambda: False):
    """Build immutable-record-derived details once, off the GUI on normal loads."""
    battle = (record.get('capture_summary') or {}).get('member_status') or {}
    origin, duration = battle.get('origin_unix_ms'), battle.get('duration_ms')
    timeline = record.get('buff_timeline') or {}
    if not finite(origin) or not finite(duration) or duration <= 0 or not timeline.get('tracks'):
        return {}
    packet = record.get('capture_backend') == 'packet'
    actors = tuple(member['id'] for member in record.get('members', ()))
    party = set(actors)
    by_actor = defaultdict(list)
    if packet:
        for i, track in enumerate(timeline['tracks']):
            if i % 256 == 0 and cancelled():
                raise InterruptedError()
            target = track.get('target_entity_id')
            if track.get('channel') == 'packet_self' and target in party:
                by_actor[target].append(track)
    apps = {}
    for actor in actors:
        if cancelled():
            raise InterruptedError()
        view = {**timeline, 'tracks': by_actor.get(actor, ())} if packet else timeline
        apps[actor] = _applications(view, actor, origin, duration, packet, cancelled)
    recipients = {actor for actor, rows in apps.items() if any(row['ranking_state'] == 'no_heals' for row in rows)}
    if not recipients:
        return apps
    hits = (timeline.get('packet_snapshot') or {}).get('hits', ())
    by_recipient = _heal_index(hits, recipients, party, origin, cancelled)
    for actor, rows in apps.items():
        for i, row in enumerate(rows):
            if i % 256 == 0 and cancelled():
                raise InterruptedError()
            if row['ranking_state'] == 'no_heals':
                row['healers'] = _healers_in_window(by_recipient.get(actor, ()), row)
                if row['healers']:
                    row['ranking_state'] = 'ranked'
    return apps
