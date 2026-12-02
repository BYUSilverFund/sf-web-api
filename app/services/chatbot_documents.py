"""Private originals under the website's existing authenticated-user access model.

There are no fund-specific user roles in the current API. A fund query parameter
can narrow a lookup but never grants access. Only indexed, consistently owned DB
records can resolve an opaque source/chunk ID to this fixed private bucket.
"""

from functools import lru_cache
from pathlib import PurePosixPath
import hashlib
import json
import re
from urllib.parse import quote

import boto3
from botocore.config import Config
from fastapi import HTTPException
from sqlalchemy import text
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from app.db import engine
from app.funds import FUND_ALIASES

BUCKET = "sf-chatbot-documents"
ACCOUNT = "673541324313"
REGION = "us-west-2"
TYPES = {
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@lru_cache(maxsize=1)
def s3_client():
    return boto3.client(
        "s3",
        region_name=REGION,
        endpoint_url=f"https://s3.{REGION}.amazonaws.com",
        config=Config(
            signature_version="s3v4",
            connect_timeout=3,
            read_timeout=5,
            retries={"total_max_attempts": 2, "mode": "standard"},
            s3={"addressing_style": "virtual"},
        ),
    )


def unavailable():
    return HTTPException(status_code=404, detail="Document not available")


def resolve(document_id, claims, fund=None):
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise HTTPException(
            status_code=403, detail="An authenticated user identity is required"
        )
    if not re.fullmatch(r"[a-f0-9]{64}", document_id):
        raise unavailable()
    with engine.connect() as connection:
        rows = list(
            connection.execute(
                text("""
            SELECT s.*, to_jsonb(s)->'metadata' AS document_metadata
            FROM chatbot.ingestion_state s
            WHERE s.processing_status='indexed' AND (
              to_jsonb(s)->'metadata'->>'source_id'=:id OR EXISTS (
                SELECT 1 FROM chatbot.embeddings e
                WHERE e.document_key=s.document_key AND e.chunk_id=:id))
            LIMIT 2
        """),
                {"id": document_id},
            ).mappings()
        )
        if len(rows) != 1:
            raise unavailable()
        row = dict(rows[0])
        ownership = list(
            connection.execute(
                text("""
            SELECT DISTINCT to_jsonb(e)->>'fund' AS fund,
                to_jsonb(e)->>'document_scope' AS scope
            FROM chatbot.embeddings e WHERE e.document_key=:key
        """),
                {"key": row["document_key"]},
            ).mappings()
        )
    if len(ownership) != 1:
        raise unavailable()
    owner, scope = ownership[0]["fund"], ownership[0]["scope"]
    if not (
        (scope == "fund" and owner in FUND_ALIASES)
        or (scope == "shared" and owner is None)
    ):
        raise unavailable()
    # UI selection only narrows results. Omitting/changing it grants no privileges:
    # the existing application authorizes all known funds to every authenticated user.
    if fund and scope == "fund" and fund != owner:
        raise unavailable()
    key = row["s3_key"]
    if (
        row["s3_bucket"] != BUCKET
        or row["document_key"] != key
        or not isinstance(key, str)
        or not key.startswith("originals/")
        or any(part in {"", ".", ".."} for part in key.split("/"))
        or "\\" in key
        or "%" in key
        or any(ord(c) < 32 or ord(c) == 127 for c in key)
    ):
        raise unavailable()
    filename = PurePosixPath(key).name
    kind = PurePosixPath(key).suffix.lower().lstrip(".")
    metadata = row["document_metadata"] or {}
    if not isinstance(metadata, dict):
        raise unavailable()
    if (
        kind not in TYPES
        or metadata.get("file_type") != kind
        or metadata.get("fund") != owner
        or metadata.get("document_scope") != scope
    ):
        raise unavailable()
    content_hash = metadata.get("content_hash", "")
    expected_id = hashlib.sha256(
        json.dumps([key, content_hash], sort_keys=True).encode()
    ).hexdigest()
    if (
        not re.fullmatch(r"[a-f0-9]{64}", content_hash)
        or metadata.get("source_id") != expected_id
    ):
        raise HTTPException(status_code=409, detail="Document revision is not verified")
    etag = (row.get("s3_etag") or "").strip('"')
    if not re.fullmatch(r"[a-fA-F0-9]{32}(?:-[1-9][0-9]*)?", etag):
        raise HTTPException(
            status_code=409, detail="Document S3 revision is not verified"
        )
    return row, filename, kind, content_hash, '"' + etag + '"'


def stream_download(document_id, claims, fund=None):
    """Resolve and stream the pinned original through the authenticated API."""
    row, filename, kind, content_hash, etag = resolve(document_id, claims, fund)
    client = s3_client()
    params = {
        "Bucket": BUCKET,
        "Key": row["s3_key"],
        "ExpectedBucketOwner": ACCOUNT,
        "IfMatch": etag,
    }
    if row.get("s3_version_id"):
        params["VersionId"] = row["s3_version_id"]
    head = client.head_object(**params)
    if head.get("ETag") != etag:
        raise HTTPException(status_code=409, detail="Original document changed")
    expected_bytes = (row["document_metadata"] or {}).get("source_bytes")
    if expected_bytes is not None and head.get("ContentLength") != expected_bytes:
        raise HTTPException(status_code=409, detail="Original document changed")
    if not 0 < head.get("ContentLength", 0) <= 25 * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail="Original document exceeds download limit"
        )
    params.update(
        ResponseContentType=TYPES[kind],
        ResponseContentDisposition="attachment; filename*=UTF-8''"
        + quote(filename, safe=""),
    )
    response = client.get_object(**params)
    body = response["Body"]

    def chunks():
        try:
            yield from body.iter_chunks(chunk_size=65536)
        finally:
            body.close()

    return StreamingResponse(
        chunks(),
        background=BackgroundTask(body.close),
        media_type=params["ResponseContentType"],
        headers={
            "Content-Disposition": params["ResponseContentDisposition"],
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-SHA256": content_hash,
        },
    )
