"""Controlled, synthetic-only tracing and outbox operations. No AWS/model/DB calls.

Usage from sf-web-api: python -m scripts.chatbot_telemetry check
Network export requires the explicit `synthetic --send` or `retry --send` command.
Never imports app.main, app.db or the chatbot/ingestion pipeline.
"""

import argparse
from contextlib import closing
import json
import sqlite3
from uuid import uuid4

from dotenv import load_dotenv

from app import observability as obs
from app.services import feedback_delivery as delivery
from app.services.chatbot_feedback import save_feedback
from app.telemetry_destination import configured


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "synthetic", "status", "retry"])
    parser.add_argument(
        "--send",
        action="store_true",
        help="Explicitly allow configured external export",
    )
    parser.add_argument(
        "--kind", choices=["thumbs_up", "thumbs_down", "flag"], default="thumbs_up"
    )
    args = parser.parse_args()
    # Matches the API's documented override behavior; only read the local file.
    load_dotenv(override=True)
    if args.action == "status":
        path = delivery.storage_path()
        if path is None or not path.is_file():
            parser.exit(1, "No feedback store configured.\n")
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            tables = {
                r[0]
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "chatbot_feedback_outbox" not in tables:
                print(
                    "No outbox entries yet. Local feedback remains in its existing table."
                )
                return
            print("state, last_error, count, max_attempts")
            for row in db.execute(
                "SELECT state, last_error, count(*), max(attempts) FROM chatbot_feedback_outbox GROUP BY state, last_error"
            ):
                print(row)
        return
    try:
        destination = configured()
    except ValueError:
        parser.exit(
            1, "Telemetry configuration is invalid; see the hosted setup guide.\n"
        )
    if destination is None:
        parser.exit(1, "Tracing is disabled. No data sent.\n")
    if args.action == "check":
        print(
            f"Valid {destination.kind} configuration (credentials not verified). No data sent."
        )
        return
    if not args.send:
        parser.exit(
            1,
            "No data sent. Add --send only after reviewing destination and privacy settings.\n",
        )
    if args.action == "retry":
        acknowledged = delivery.deliver_due(destination)
        print(
            f"Provider-acknowledged feedback deliveries: {acknowledged}. Inspect status for remaining reports."
        )
        return
    if delivery.storage_path() is None:
        parser.exit(
            1,
            "Configure an absolute CHATBOT_FEEDBACK_DB_PATH for correlation and feedback.\n",
        )
    request_id = str(uuid4())
    ids = {}

    @obs.traced("observability.synthetic", "CHAIN")
    def synthetic():
        obs.request_metadata(request_id)
        span = obs.current_span()
        span.set_attribute("silverfund.synthetic", True)
        context = span.get_span_context()
        ids.update(
            trace_id=f"{context.trace_id:032x}", span_id=f"{context.span_id:016x}"
        )
        yield "synthetic"

    provider = obs.initialize()
    if provider is None:
        parser.exit(1, "Tracing could not initialize. No success claimed.\n")
    try:
        list(
            obs.with_feedback_identity(synthetic(), "synthetic-only", "synthetic-only")
        )
        provider.force_flush(timeout_millis=5000)
        # A flush means the queue drained, NOT that the collector persisted a trace.
        print(json.dumps({"requestId": request_id, **ids}))
        print(
            "Synthetic trace export attempted. Verify it in the dashboard; flush is not an ingestion acknowledgment."
        )
        receipt = save_feedback(
            {
                "submissionId": str(uuid4()),
                "requestId": request_id,
                "kind": args.kind,
                "reason": "other",
                "question": "Synthetic test question",
                "answer": "Synthetic test answer",
                "sources": [],
                "fund": None,
                "comment": "Synthetic feedback test; no research or real conversation.",
            },
            subject="synthetic-only",
            issuer="synthetic-only",
        )
        print(
            f"Synthetic feedback locally saved: {receipt['feedbackId']}. This does not confirm hosted delivery."
        )
        print(
            "Run status, then retry --send if needed; a running API also drains the outbox."
        )
    finally:
        obs.shutdown()


if __name__ == "__main__":
    main()
