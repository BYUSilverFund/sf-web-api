"""Offline, read-only comparison of two self-contained feedback snapshots.

Print aggregate counts, fixed blocker codes and hashes only. This command never
merges, restores, resets an outbox, contacts a provider, or opens a writable DB.
Use separately approved, verified online backups rather than live database files.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3


KEYS = {
    "chatbot_feedback": "feedback_id",
    "chatbot_feedback_outbox": "feedback_id",
    "chatbot_trace_links": "request_id",
}
STATES = {"pending", "delivered", "cancelled"}
COLUMNS = {
    "chatbot_feedback": {
        "feedback_id",
        "reporter_key",
        "submission_id",
        "request_id",
        "kind",
        "payload_json",
        "payload_hash",
        "created_at",
        "review_status",
    },
    "chatbot_feedback_outbox": {
        "feedback_id",
        "target",
        "span_id",
        "payload_json",
        "state",
        "attempts",
        "next_attempt_at",
        "lease_until",
        "lease_token",
        "delivered_at",
        "last_error",
    },
    "chatbot_trace_links": {
        "request_id",
        "reporter_key",
        "trace_id",
        "span_id",
        "fund",
        "target",
        "created_at",
    },
}


class ReviewError(ValueError):
    """Fixed code only; never include a path, SQLite error or source value."""


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass
class Snapshot:
    schema: list
    rows: dict
    rowids: dict
    inventory: dict


def _read_snapshot(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 128 * 1024 * 1024:
        raise ReviewError("snapshot_size_or_type")
    if any(
        Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ReviewError("self_contained_snapshot_required")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ReviewError("snapshot_integrity")
        schema = db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        ).fetchall()
        tables = {r[1] for r in schema if r[0] == "table"}
        if tables != set(KEYS) or any(
            r[0] not in {"table", "index"}
            or (r[3] and "CREATE VIRTUAL TABLE" in r[3].upper())
            for r in schema
        ):
            raise ReviewError("unsupported_schema")
        rows, rowids, inventory = {}, {}, {}
        for table, key in KEYS.items():
            columns = db.execute(f"PRAGMA table_info({table})").fetchall()
            if {r[1] for r in columns} != COLUMNS[table] or not any(
                r[1] == key and r[5] == 1 for r in columns
            ):
                raise ReviewError("unsupported_columns_or_primary_key")
            if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 100000:
                raise ReviewError("snapshot_row_limit")
            cursor = db.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid")
            names = [r[0] for r in cursor.description]
            complete = cursor.fetchall()
            rows[table], rowids[table] = {}, {}
            for values in complete:
                row = dict(zip(names, values, strict=True))
                rowid = row.pop("rowid")
                identity = row[key]
                if (
                    identity in rows[table]
                    or not isinstance(identity, str)
                    or not identity
                ):
                    raise ReviewError("invalid_identity")
                rows[table][identity] = row
                rowids[table][identity] = rowid
            inventory[table] = {"rows": len(complete), "rows_sha256": digest(complete)}
        db.rollback()
    if before != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ReviewError("snapshot_changed_during_review")
    return Snapshot(schema, rows, rowids, {"file_sha256": before, "tables": inventory})


def read_snapshot(path):
    try:
        return _read_snapshot(path)
    except ReviewError:
        raise
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        raise ReviewError("snapshot_review_failed") from None


def pending_order(snapshot):
    groups = defaultdict(list)
    rows = snapshot.rows["chatbot_feedback_outbox"]
    for identity in sorted(rows, key=snapshot.rowids["chatbot_feedback_outbox"].get):
        row = rows[identity]
        if row["state"] == "pending":
            groups[(row["target"], row["span_id"])].append(identity)
    return groups


def correlation_blockers(rows):
    blockers = set()
    unique = {}
    for identity, row in rows["chatbot_feedback"].items():
        pair = (row["reporter_key"], row["submission_id"])
        if pair in unique and unique[pair] != identity:
            blockers.add("submission_identity_conflict")
        unique[pair] = identity
        if not isinstance(row["payload_json"], str):
            raise ReviewError("feedback_payload_invalid")
        if (
            hashlib.sha256(row["payload_json"].encode()).hexdigest()
            != row["payload_hash"]
        ):
            blockers.add("feedback_payload_hash_mismatch")
        payload = json.loads(row["payload_json"])
        if not isinstance(payload, dict) or (
            payload.get("requestId"),
            payload.get("submissionId"),
            payload.get("kind"),
        ) != (row["request_id"], row["submission_id"], row["kind"]):
            blockers.add("feedback_payload_identity_conflict")
    for identity, row in rows["chatbot_feedback_outbox"].items():
        if row["state"] not in STATES:
            blockers.add("unknown_outbox_state")
        if row["lease_until"] or row["lease_token"]:
            blockers.add("outbox_lease_requires_review")
        feedback = rows["chatbot_feedback"].get(identity)
        data = json.loads(row["payload_json"])
        if not isinstance(data, dict):
            blockers.add("outbox_payload_invalid")
            continue
        link = rows["chatbot_trace_links"].get(data.get("request_id"))
        if not feedback or not link:
            blockers.add("outbox_correlation_missing")
            continue
        if (
            data.get("feedback_id") != identity
            or data.get("request_id") != feedback["request_id"]
            or data.get("kind") != feedback["kind"]
            or data.get("span_id") != row["span_id"]
            or data.get("span_id") != link["span_id"]
            or data.get("trace_id") != link["trace_id"]
            or data.get("fund") != link["fund"]
            or row["target"] != link["target"]
            or feedback["reporter_key"] != link["reporter_key"]
        ):
            blockers.add("outbox_correlation_conflict")
    return blockers


def _review_snapshots(baseline, current):
    baseline, current = read_snapshot(baseline), read_snapshot(current)
    blockers = set()
    same_schema = baseline.schema == current.schema
    if not same_schema:
        blockers.add("schema_mismatch")
    union, counts = {}, {}
    for table in KEYS:
        left, right = baseline.rows[table], current.rows[table]
        common = left.keys() & right.keys()
        conflicts = {key for key in common if left[key] != right[key]}
        if conflicts:
            blockers.add(table + "_identity_conflict")
        counts[table] = {
            "baseline_only": len(left.keys() - right.keys()),
            "current_only": len(right.keys() - left.keys()),
            "identical_ids": len(common - conflicts),
            "conflicting_ids": len(conflicts),
            "distinct_ids": len(left.keys() | right.keys()),
        }
        union[table] = {**left, **right}
    # Never choose between conflicting rows: union is used only for diagnostics.
    if not any(counts[t]["conflicting_ids"] for t in KEYS) and same_schema:
        blockers.update(correlation_blockers(union))
    before, after = pending_order(baseline), pending_order(current)
    ambiguous = sum(before[g] != after[g] for g in before.keys() & after.keys())
    if ambiguous:
        blockers.add("pending_fifo_requires_review")
    return {
        "operation": "offline_feedback_recovery_review",
        "inputs_read_only": True,
        "schema_matches": same_schema,
        "baseline": baseline.inventory,
        "current": current.inventory,
        "identities": counts,
        "outbox_states": {
            name: dict(
                Counter(
                    r["state"] if r["state"] in STATES else "unknown"
                    for r in s.rows["chatbot_feedback_outbox"].values()
                )
            )
            for name, s in (("baseline", baseline), ("current", current))
        },
        "pending_fifo_groups_requiring_review": ambiguous,
        "blockers": sorted(blockers),
        "ready_for_separately_authorized_recovery": not blockers,
        "database_writes": 0,
        "network_calls": 0,
    }


def review_snapshots(baseline, current):
    try:
        return _review_snapshots(baseline, current)
    except ReviewError:
        raise
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        raise ReviewError("snapshot_review_failed") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-snapshot", type=Path, required=True)
    parser.add_argument("--current-snapshot", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = review_snapshots(args.baseline_snapshot, args.current_snapshot)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        # SQLite errors and malformed JSON can contain private paths or values.
        print(
            json.dumps(
                {
                    "operation": "offline_feedback_recovery_review",
                    "ready_for_separately_authorized_recovery": False,
                    "blockers": ["snapshot_review_failed"],
                    "database_writes": 0,
                    "network_calls": 0,
                }
            )
        )
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ready_for_separately_authorized_recovery"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
