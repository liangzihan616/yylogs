# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze local damage journals without inferring fight duration or missing events."""
from collections import defaultdict
import csv
from datetime import datetime
from decimal import Decimal, localcontext
import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from yylogs.dungeon_identity import resolve_dungeon_identity
from yylogs.runtime_scope import entity_id, is_saved_dungeon_sid

SCHEMA = "yylogs.damage-journal.v1"
MAX_JOURNAL_BYTES = 16 * 1024 * 1024
MAX_BUNDLE_BYTES = 6 * MAX_JOURNAL_BYTES + 65536
MAX_LINES = 100_000
MAX_LINE_BYTES = 64 * 1024
EVENT_KEYS = ["sequence", "observed_at", "observed_offset_seconds_exact", "source_entity_id", "receiver_entity_id", "event_name", "route", "skill_id", "calcpoint_id", "damage_exact", "hurt_exact", "absorbed_heal_exact", "flag"]
SKILL_KEYS = ["source_entity_id", "skill_id", "name", "name_source", "calcpoint_id", "damage_exact", "records", "positive_records", "zero_records", "average_exact", "maximum_exact"]


def exact_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError("Invalid journal numeric field")
    n = Decimal(value)
    if (not n.is_finite() or n < 0 or n.adjusted() > 80
            or n.as_tuple().exponent < -48 or len(n.as_tuple().digits) > 128):
        raise ValueError("Invalid damage value")
    return n


def read_bytes(path, limit):
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Damage journal exceeds size limit")
    return raw


def read_json(value, **kwargs):
    try:
        obj = json.loads(value, **kwargs)
    except RecursionError as e:
        raise ValueError("Damage journal JSON exceeds nesting limit") from e
    if not isinstance(obj, dict):
        raise ValueError("Damage journal entry must be an object")
    return obj


def _parse_journal(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_JOURNAL_BYTES:
        raise ValueError("Invalid journal data or size")
    events = []
    first = previous = scope = None
    sequences = set()
    for line_number, line in enumerate(BytesIO(raw), start=1):
        if line_number > MAX_LINES or len(line) > MAX_LINE_BYTES:
            raise ValueError("Damage journal line limit exceeded")
        if not line.strip():
            continue
        record = read_json(line, parse_float=Decimal)
        message = record.get("message", {})
        payload = message.get("payload", {}) if isinstance(message, dict) else {}
        if not isinstance(payload, dict) or payload.get("kind") != "damage_candidate":
            continue
        fields = payload["fields"]
        receiver = payload["receiver_context"]
        scene = payload["scene"]
        if not all(isinstance(value, dict) for value in (fields, receiver, scene)):
            raise ValueError("Invalid damage journal observation")
        dungeon_sid = scene["dungeon_sid"]
        if type(dungeon_sid) is not int or (dungeon_sid != -1 and not is_saved_dungeon_sid(dungeon_sid)):
            raise ValueError("Unsupported damage journal PVE scope")
        current_scope = (dungeon_sid, entity_id(scene["scene_id"]))
        if scope is None:
            scope = current_scope
        elif scope != current_scope:
            raise ValueError("Damage journal cannot mix scenes")
        source = entity_id(fields["fromer_id"])
        target = entity_id(receiver["receiver_entity_id"])
        if receiver.get("receiver_identity_verified") is not True:
            raise ValueError("Unverified journal receiver")
        event_name, route = receiver["event_name"], receiver["method"]
        if not all(isinstance(value, str) and 0 < len(value) <= 128 for value in (event_name, route)):
            raise ValueError("Invalid damage journal event name or route")
        seq = payload["sequence"]
        if type(seq) is not int or seq < 0 or seq in sequences:
            raise ValueError("Invalid or duplicate sequence")
        sequences.add(seq)
        observed = datetime.fromisoformat(record["received_at"])
        if observed.utcoffset() is None or (previous is not None and observed < previous):
            raise ValueError("Missing timezone or invalid journal timestamp order")
        if first is None:
            first = observed
        previous = observed
        delta = observed - first
        offset = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
        skill, calcpoint = fields["skill_id"], fields["calcpoint_id"]
        flag = fields.get("flag")
        if type(skill) is not int or type(calcpoint) is not int or (flag is not None and type(flag) is not int):
            raise ValueError("Invalid damage journal skill, calculation point, or flag")
        event = dict(sequence=seq, observed_at=record["received_at"], observed_offset_seconds_exact=str(offset),
                     source_entity_id=source, receiver_entity_id=target, event_name=event_name,
                     route=route, skill_id=skill, calcpoint_id=calcpoint, flag=flag)
        for key in ("damage", "hurt", "absorbed_heal"):
            event[key + "_exact"] = str(exact_number(fields[key])) if key in fields else None
        if event["damage_exact"] is None:
            raise ValueError("Missing damage amount")
        events.append(event)
    if not events:
        raise ValueError("Damage journal contains no damage observations")
    return events, scope[0]


def parse_journal(raw):
    return _parse_journal(raw)[0]


def build_report(raw, source_path=None):
    events, dungeon_sid = _parse_journal(raw)
    by_source = defaultdict(list)
    for event in events:
        by_source[event["source_entity_id"]].append(event)
    with localcontext(prec=136):
        total = sum((Decimal(e["damage_exact"]) for e in events), Decimal(0))
        members, details = [], {}
        for index, (entity, subset) in enumerate(by_source.items(), start=1):
            amount = sum((Decimal(e["damage_exact"]) for e in subset), Decimal(0))
            members.append(dict(id=entity, name=f"角色 {index}", level=None, local=False, damage=float(amount),
                                damage_exact=str(amount), taken=None, healing=None, dps=None, rdps=None,
                                damage_share=float(amount / total) if total else 0, event_count=len(subset),
                                zero_observed_events=False, identity_label_source="observed_source_order"))
            groups = defaultdict(list)
            for e in subset:
                groups[(e["skill_id"], e["calcpoint_id"])].append(Decimal(e["damage_exact"]))
            rows = []
            for (skill, calc), values in groups.items():
                subtotal = sum(values, Decimal(0))
                average = subtotal / len(values)
                rows.append(dict(source_entity_id=entity, skill_id=skill, calcpoint_id=calc, name=None,
                                 damage=float(subtotal), damage_exact=str(subtotal), records=len(values),
                                 positive_records=sum(v > 0 for v in values), zero_records=sum(v == 0 for v in values),
                                 average=float(average), average_exact=str(average),
                                 maximum=float(max(values)), maximum_exact=str(max(values)), uses=None, hits=None,
                                 critical_percent=None, insight_percent=None, graze_percent=None))
            from yylogs.game_names import apply_label
            for row in rows:
                apply_label(row, "skill", row["skill_id"])
            rows.sort(key=lambda row: Decimal(row["damage_exact"]), reverse=True)
            details[entity] = dict(status="journal_verified", rows=rows, total=float(amount), total_exact=str(amount))
    members.sort(key=lambda row: Decimal(row["damage_exact"]), reverse=True)
    positive = sum(Decimal(e["damage_exact"]) > 0 for e in events)
    digest = hashlib.sha256(raw).hexdigest()
    encounter = resolve_dungeon_identity(dungeon_sid)
    return dict(id="damage_journal_" + digest, account=None, timestamp=events[0]["observed_at"],
                timestamp_kind="first_observed_candidate_not_pull", dungeon_sid=dungeon_sid,
                dungeon_name=encounter["dungeon_name"], encounter=encounter, encounter_label=encounter["label"],
                record_kind="saved_damage_journal", duration=None, duration_label="战斗时长未验证",
                duration_kind="unknown_no_dps_inferred", observed_span_seconds_exact=events[-1]["observed_offset_seconds_exact"],
                members=members, team_damage=float(total), team_damage_exact=str(total), team_taken=None,
                team_healing=None, team_dps=None, rdps=None, rdps_supported=False, buffs=[],
                verified=True, validation_scope="local_journal_internal_reconciliation",
                source_path=str(source_path) if source_path else None, source_sha256=digest,
                numeric_account_verified=False, cache_stat_type=None, sampled_presence_only=False,
                exact_damage_events=False, event_candidate_records=True, full_event_coverage_verified=False,
                party_membership_verified=False, encounter_start_verified=False, encounter_end_verified=False,
                skill_details=details, damage_events=events, event_count=len(events), positive_event_count=positive,
                zero_event_count=len(events)-positive, capture_active=False)


def load_journal(path):
    path = Path(path)
    if path.is_dir():
        path = path / "entry_events.jsonl"
    if path.suffix.lower() == ".jsonl":
        raw = read_bytes(path, MAX_JOURNAL_BYTES)
    else:
        bundle = read_json(read_bytes(path, MAX_BUNDLE_BYTES))
        embedded = bundle.get("raw_journal_utf8")
        if bundle.get("schema") != SCHEMA or not isinstance(embedded, str):
            raise ValueError("Unsupported damage-journal report")
        raw = embedded.encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != bundle.get("raw_journal_sha256"):
            raise ValueError("Damage journal content hash mismatch")
    return build_report(raw, path), raw


def save_journal(raw, destination, *, encounter=None):
    report = build_report(raw)
    destination = Path(destination)
    if destination.suffix.lower() != ".json":
        raise ValueError("Damage report must use .json")
    envelope = dict(schema=SCHEMA, raw_journal_sha256=report["source_sha256"], raw_journal_utf8=raw.decode("utf-8"),
                    audit=dict(event_count=report["event_count"], positive=report["positive_event_count"],
                               zero=report["zero_event_count"], damage_exact=report["team_damage_exact"]))
    if isinstance(encounter, dict):
        envelope["encounter"] = encounter
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                prefix=".journal-", suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            json.dump(envelope, f, ensure_ascii=False, indent=2)
        load_journal(temporary)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


def import_journal(path, store):
    report, raw = load_journal(path)
    destination = Path(store) / (report["id"] + ".json")
    if destination.exists():
        _, previous_raw = load_journal(destination)
        if previous_raw != raw:
            raise ValueError("Conflicting saved journal")
    else:
        save_journal(raw, destination)
    return load_journal(destination)[0]


def csv_row(row):
    return {key: ("'" + value if isinstance(value, str)
                  and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")))
                  else value) for key, value in row.items()}


def write_event_csv(report, destination, member_id=None):
    rows = report["damage_events"]
    if member_id is not None:
        rows = [x for x in rows if x["source_entity_id"] == member_id]
    encounter = report.get("encounter") or resolve_dungeon_identity(report.get("dungeon_sid"))
    fields = ["副本名称", "Boss序号", "Boss名称", "遭遇标签", "副本SID", *EVENT_KEYS]
    with Path(destination).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(csv_row({**row, "副本名称": encounter.get("dungeon_name") or encounter.get("catalog_name") or "",
                             "Boss序号": encounter.get("boss_order") or "",
                             "Boss名称": encounter.get("boss_name") or "",
                             "遭遇标签": encounter.get("label") or "",
                             "副本SID": encounter.get("dungeon_sid", report.get("dungeon_sid", ""))}))
    return len(rows)


def write_skill_csv(report, member_id, destination):
    rows = report["skill_details"][member_id]["rows"]
    encounter = report.get("encounter") or resolve_dungeon_identity(report.get("dungeon_sid"))
    fields = [*SKILL_KEYS, "副本名称", "Boss序号", "Boss名称", "遭遇标签", "副本SID"]
    with Path(destination).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(csv_row({**row,
            "副本名称": encounter.get("dungeon_name") or encounter.get("catalog_name") or "",
            "Boss序号": encounter.get("boss_order") or "",
            "Boss名称": encounter.get("boss_name") or "",
            "遭遇标签": encounter.get("label") or report.get("encounter_label", ""),
            "副本SID": encounter.get("dungeon_sid", report.get("dungeon_sid", ""))})
            for row in rows)
    return len(rows)
