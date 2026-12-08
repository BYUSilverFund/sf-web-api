"""Export submitted feedback for human review and later regression labeling.

Read-only SQLite access; never calls a model, changes review state, or publishes
reported statements as expected answers. Keep exports private.
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    private = (Path.cwd() / ".local-chatbot").resolve()
    if not args.output.resolve().is_relative_to(private):
        parser.error("Private exports must remain under .local-chatbot")
    with closing(
        sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    ) as connection:
        rows = connection.execute(
            "SELECT feedback_id, payload_json, created_at, review_status FROM chatbot_feedback "
            "WHERE review_status != 'withdrawn' ORDER BY created_at, feedback_id"
        ).fetchall()
    candidates = []
    for feedback_id, payload, created, status in rows:
        reported = json.loads(payload)
        candidates.append(
            {
                "case_id": feedback_id,
                "kind": reported["kind"],
                "request_id": reported["requestId"],
                "submission_id": reported["submissionId"],
                "context": reported.get("context", []),
                "resolved_question": reported.get("resolvedQuestion"),
                "question": reported["question"],
                "fund": reported["fund"],
                "sources": reported["sources"],
                "reported_answer": reported["answer"],
                "reason": reported["reason"],
                "comment": reported["comment"],
                "created_at": created,
                "review_status": status,
                "review_required": True,
                "expected_behavior": None,
                "snapshot_origin": "client_reported",
            }
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(candidates, indent=2))
    print(f"Exported {len(candidates)} review candidates")


if __name__ == "__main__":
    main()
