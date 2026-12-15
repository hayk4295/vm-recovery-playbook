#!/usr/bin/env python3
"""Assess VM recovery drill readiness from local backup and drill records."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

MAX_BYTES = 1024 * 1024
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
CHECKS = ("boot", "service", "data")


def text(obj, key, limit=160):
    obj = mapping(obj, "record")
    val = obj.get(key)
    if not isinstance(val, str) or not 1 <= len(val.strip()) <= limit:
        raise ValueError(f"{key}: nonblank text required")
    return val.strip()


def mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label}: object required")
    return value


def timestamp(obj, key):
    raw = text(obj, key, 64)
    if not STAMP.fullmatch(raw):
        raise ValueError(f"{key}: ISO timestamp with seconds and explicit UTC offset required")
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError(f"{key}: invalid timestamp") from None


def utc(dt):
    return dt.isoformat().replace("+00:00", "Z")


def limit(policy, key):
    value = policy.get(key)
    if type(value) is not int or not 0 <= value <= 1440 * 365:
        raise ValueError(f"{key}: whole minutes in 0–525600 required")
    return value


def read_local(path):
    with path.open("rb") as f:
        data = f.read(MAX_BYTES+1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{path.name}: exceeds 1 MiB input limit")
    return mapping(json.loads(data), "input")


def prepare_backup(entry):
    key = text(entry, "backup_id")
    vm = text(entry, "vm")
    capture = timestamp(entry, "recovery_point_at")
    complete = timestamp(entry, "completed_at")
    if complete < capture:
        raise ValueError(f"{key}: backup completed before its recovery point")
    outcome = text(entry, "verification", 12)
    if outcome not in ("passed","failed","not-run"):
        raise ValueError(f"{key}: invalid verification status")
    verified = timestamp(entry, "verified_at") if outcome != "not-run" else None
    if verified and verified < complete:
        raise ValueError(f"{key}: verification precedes backup completion")
    if outcome == "not-run" and entry.get("verified_at") is not None:
        raise ValueError(f"{key}: not-run verification must have no verified_at timestamp")
    if outcome == "passed":
        text(entry, "evidence_ref", 240)
    state = text(entry, "state", 16)
    if state not in ("available", "unavailable"):
        raise ValueError(f"{key}: invalid inventory state")
    return key, {"vm":vm, "capture":capture, "complete":complete,
                 "outcome":outcome, "verified":verified, "state":state}


def assess(inventory, drill):
    raw_policy = mapping(drill.get("objectives"), "objectives")
    rto_limit, rpo_limit = (limit(raw_policy, k) for k in ("rto_minutes","rpo_minutes"))
    vm = text(drill, "vm")
    outage = timestamp(drill, "outage_at")
    started = timestamp(drill, "recovery_started_at")
    service_up = timestamp(drill, "service_verified_at")
    if not outage <= started <= service_up:
        raise ValueError("recovery times must follow outage → recovery start → service verification")
    chosen = text(drill, "backup_id_used")
    isolation = drill.get("isolated_environment")
    if type(isolation) is not bool:
        raise ValueError("isolated_environment must be true or false")
    checks = mapping(drill.get("checks"), "checks")
    if set(checks) != set(CHECKS) or any(type(checks[k]) is not bool for k in CHECKS):
        raise ValueError("checks must include boot, service and data booleans")
    backup_data = inventory.get("backups")
    if not isinstance(backup_data, list) or not 1 <= len(backup_data) <= 5000:
        raise ValueError("inventory needs 1–5000 backups")
    records = {}
    candidates = []
    excluded = []
    for record in backup_data:
        key, b = prepare_backup(record)
        if key in records:
            raise ValueError(f"duplicate backup ID: {key}")
        records[key] = b
        if b["vm"] != vm:
            continue
        reasons = []
        if b["state"] != "available":
            reasons.append("not marked available in inventory")
        if b["capture"] > outage:
            reasons.append("recovery point after outage")
        if b["complete"] > started:
            reasons.append("backup completed after recovery started")
        if b["outcome"] != "passed":
            reasons.append("inventory verification not passed")
        elif b["verified"] > started:
            reasons.append("inventory verification happened after recovery started")
        if reasons:
            excluded.append({"backup_id":key,"reasons":reasons})
        else:
            candidates.append((b["capture"], key))
    if chosen not in records or records[chosen]["vm"] != vm:
        raise ValueError("backup_id_used must identify a backup for the drill VM")
    captured = records[chosen]["capture"]
    if captured > outage:
        raise ValueError("chosen backup recovery point is after the outage; RPO cannot be measured")
    report_candidates = [
        {"backup_id":key, "recovery_point_at":utc(c),
         "estimated_data_age_seconds":(outage-c).total_seconds(),
         "within_rpo":(outage-c).total_seconds() <= rpo_limit*60}
        for c,key in sorted(candidates, key=lambda p: (-p[0].timestamp(), p[1]))
    ]
    elapsed = (service_up-outage).total_seconds()
    lost = (outage-captured).total_seconds()
    chosen_ok = any(x["backup_id"]==chosen for x in report_candidates)
    blockers = []
    if not chosen_ok:
        blockers.append("chosen backup was not verified and eligible at recovery start")
    if not isolation:
        blockers.append("drill did not report an isolated recovery environment")
    if elapsed > rto_limit*60:
        blockers.append("RTO objective missed")
    if lost > rpo_limit*60:
        blockers.append("RPO objective missed")
    blockers.extend(f"{key} check not passed" for key in CHECKS if not checks[key])
    return {
        "vm":vm, "outage_at":utc(outage),"recovery_started_at":utc(started),
        "service_verified_at":utc(service_up), "chosen_backup":chosen,
        "objectives":{"rto_minutes":rto_limit,"rpo_minutes":rpo_limit},
        "measured":{"rto_seconds":elapsed,"rpo_seconds":lost}, "checks":checks,
        "recommended_backup":report_candidates[0]["backup_id"] if report_candidates else None,
        "eligible_backups":report_candidates,"excluded_backups":excluded,
        "result":"passed" if not blockers else "needs-review","blockers":blockers,
        "suggested_manual_steps":[
            "Review inventory and permission to restore; preserve the source VM.",
            "Select an eligible recovery point and confirm the data age meets the RPO.",
            "Arrange a separate isolated recovery target under your team's approved procedures.",
            "Document the start, service check and evidence for boot, service and data.",
            "Compare measured objectives, log any exceptions, and assign follow-up work.",
        ],
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inventory", type=Path, help="local backup inventory JSON")
    p.add_argument("drill", type=Path, help="local completed drill JSON")
    args = p.parse_args(argv)
    try:
        report = assess(read_local(args.inventory), read_local(args.drill))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Invalid recovery records: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 1 if report["blockers"] else 0


if __name__ == "__main__":
    sys.exit(main())
