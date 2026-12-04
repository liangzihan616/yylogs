# SPDX-License-Identifier: GPL-3.0-or-later
"""Count observed damage outcomes; settlement category amounts are not counts."""
from collections import Counter

RESULTS = ('normal', 'critical', 'insight', 'graze')
PERCENT_FIELDS = {result: result + '_percent' for result in RESULTS[1:]}
_RESULT_MASK = 0xFF000000
_RESULT_BY_FLAGS = {
    0: 'normal',
    0x01000000: 'graze',
    0x02000000: 'insight',
    0x04000000: 'critical',
}


def packet_hit_result(row):
    # Checked against per-target ORD_DMG / ABR_DMG / BASH_DMG / CRI_DMG
    # amounts with conserved totals. Zero damage is not an outcome sample.
    flags = row.get('damageFlags')
    if (row.get('eventKind') != 'server_behit_without_anim' or row['amount'] <= 0
            or not isinstance(flags, str) or not 1 <= len(flags) <= 10
            or not flags.isascii() or not flags.isdecimal()):
        return None
    flags = int(flags)
    if flags > 0xFFFFFFFF or flags & 3 != 3:
        return None
    return _RESULT_BY_FLAGS.get(flags & _RESULT_MASK)


def hit_result_statistics(counts, *, complete=False):
    if not counts or set(counts) - set(RESULTS):
        return {}
    size = sum(counts.values())
    if not size:
        return {}
    return {'hit_result_sample_count': size, 'hit_result_counts': dict(counts),
            'hit_result_basis': 'reconciled' if complete else 'observed',
            **{field: 100 * counts.get(result, 0) / size
               for result, field in PERCENT_FIELDS.items()}}


def merge_hit_result_statistics(rows):
    if not all(row.get('hit_result_counts') for row in rows):
        return {}
    counts = Counter()
    for row in rows:
        counts.update(row['hit_result_counts'])
    return hit_result_statistics(
        counts, complete=all(row.get('hit_result_basis') == 'reconciled' for row in rows))
