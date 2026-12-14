from datetime import date
import hashlib
import json
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError
from pydantic import BaseModel, Field, JsonValue, StringConstraints, field_validator

from app.auth import COGNITO_ISSUER, cognito_auth
from app.funds import normalize_fund
from app.observability import (
    ChatStreamingResponse,
    sse_iterator,
    with_feedback_identity,
)
from app.services.chatbot import stream_chat_events
from app.services import local_research
from app.services.chatbot_feedback import (
    FeedbackConflict,
    FeedbackNotFound,
    FeedbackUnavailable,
    remove_rating,
    save_feedback,
)

router = APIRouter()


class ConversationContext(BaseModel):
    topic: (
        Literal[
            "market_calendar", "data_dates", "funds", "research", "metrics", "website"
        ]
        | None
    ) = None
    metric: (
        Literal[
            "dividend yield",
            "tracking error",
            "information ratio",
            "portfolio value",
            "price target",
            "target price",
            "sharpe ratio",
            "volatility",
            "beta",
            "alpha",
            "total return",
            "return",
            "dividends",
            "holdings",
            "positions",
            "weight",
        ]
        | None
    ) = None
    as_of: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    intent: Literal["holdings"] | None = None
    model_config = {"extra": "forbid"}
    subjects: list[
        Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9.-]{0,19}$")]
    ] = Field(default_factory=list, max_length=8)
    fund: str | None = None

    @field_validator("fund", mode="before")
    @classmethod
    def context_fund(cls, value):
        return (
            None
            if value in (None, "all_funds", "All Funds", "All funds")
            else normalize_fund(value)
        )


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    context: list[ConversationContext] = Field(default_factory=list, max_length=6)

    fund: (
        Literal["undergrad", "quant", "brigham_capital", "grad", "quant_paper"] | None
    ) = None

    @field_validator("fund", mode="before")
    @classmethod
    def validate_fund(cls, value):
        if value is None or value in ("all_funds", "All funds", "All Funds"):
            return None
        if value == "" or (isinstance(value, str) and not value.strip()):
            raise ValueError("fund must be a supported fund or all_funds")
        return normalize_fund(value)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("message must not be blank")
        return value


@router.post("/stream", summary="Stream a chatbot response")
def stream_chat(
    request: ChatRequest,
    _claims: dict = Depends(cognito_auth),
) -> StreamingResponse:
    request_id = str(uuid4())
    events = (
        stream_chat_events(
            request.message,
            request_id,
            request.fund,
            context=[
                item.model_dump(mode="json", exclude_none=True)
                for item in request.context
            ],
        )
        if request.context
        else (
            stream_chat_events(request.message, request_id, request.fund)
            if request.fund
            else stream_chat_events(request.message, request_id)
        )
    )
    return ChatStreamingResponse(
        sse_iterator(
            with_feedback_identity(
                events, _claims.get("sub"), _claims.get("iss") or COGNITO_ISSUER
            )
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class FeedbackRequest(BaseModel):
    """An explicit report; reported content is not a trusted server transcript."""

    model_config = {"extra": "forbid"}
    submissionId: UUID
    requestId: UUID
    kind: Literal["thumbs_up", "thumbs_down", "flag"]
    reason: Literal[
        "incorrect_financial_information",
        "conflicting_targets",
        "incorrect_attribution",
        "unsupported_answer",
        "incorrect_citation",
        "other",
    ] = "other"
    question: str = Field(min_length=1, max_length=4000)
    answer: str = Field(min_length=1, max_length=32000)
    fund: (
        Literal["undergrad", "quant", "brigham_capital", "grad", "quant_paper"] | None
    ) = None
    sources: list[dict[str, JsonValue]] = Field(default_factory=list, max_length=32)
    comment: str = Field(default="", max_length=2000)
    context: list[ConversationContext] = Field(default_factory=list, max_length=6)
    resolvedQuestion: str | None = Field(default=None, max_length=4500)

    @field_validator("fund", mode="before")
    @classmethod
    def feedback_fund(cls, value):
        return ChatRequest.validate_fund(value)

    @field_validator("question", "answer")
    @classmethod
    def nonempty_snapshot(cls, value):
        if not value.strip():
            raise ValueError("Feedback question and answer must not be blank")
        return value

    @field_validator("sources")
    @classmethod
    def bounded_sources(cls, value):
        if len(json.dumps(value, allow_nan=False)) > 60000:
            raise ValueError("Source snapshot exceeds feedback budget")
        return value


@router.post("/feedback", summary="Save chatbot ratings or flagged feedback")
def submit_feedback(request: FeedbackRequest, claims: dict = Depends(cognito_auth)):
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=403, detail="An authenticated user identity is required"
        )
    try:
        payload = request.model_dump(mode="json")
        if not payload["context"]:
            payload.pop("context")
        if payload["resolvedQuestion"] is None:
            payload.pop("resolvedQuestion")
        return save_feedback(
            payload,
            subject=subject,
            issuer=claims.get("iss") or COGNITO_ISSUER,
        )
    except FeedbackConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FeedbackUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Feedback could not be saved. Please try again later.",
        ) from exc


@router.delete("/feedback/{feedback_id}", summary="Remove your own chatbot rating")
def remove_feedback(feedback_id: UUID, claims: dict = Depends(cognito_auth)):
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=403, detail="An authenticated user identity is required"
        )
    try:
        return remove_rating(
            str(feedback_id),
            subject=subject,
            issuer=claims.get("iss") or COGNITO_ISSUER,
        )
    except FeedbackNotFound as exc:
        raise HTTPException(status_code=404, detail="Rating not found") from exc
    except FeedbackUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Feedback could not be removed. Please try again later.",
        ) from exc


@router.get(
    "/documents/{document_id}", summary="Download an authenticated indexed original"
)
def download_document(
    document_id: str, fund: str | None = None, _claims: dict = Depends(cognito_auth)
):
    if not isinstance(_claims.get("sub"), str) or not _claims["sub"].strip():
        raise HTTPException(
            status_code=403, detail="An authenticated user identity is required"
        )
    if local_research.configured() is None:
        from app.services.chatbot_documents import stream_download

        try:
            selected = ChatRequest.validate_fund(fund)
            return stream_download(document_id, _claims, selected)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="Document not available"
            ) from None
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            status = (
                409
                if code in {"412", "PreconditionFailed"}
                else 404
                if code in {"404", "NoSuchKey", "NoSuchVersion", "AccessDenied", "403"}
                else 503
            )
            raise HTTPException(
                status_code=status, detail="Document not available"
            ) from None
        except (BotoCoreError, SQLAlchemyError):
            raise HTTPException(
                status_code=503, detail="Document download unavailable"
            ) from None
    import re

    if not re.fullmatch(r"[a-f0-9]{64}", document_id):
        raise HTTPException(status_code=404, detail="Workbook not found")
    try:
        scope = ChatRequest.validate_fund(fund)
        if scope not in (None, "grad"):
            raise HTTPException(
                status_code=404, detail="Workbook not found in selected fund"
            )
        document = local_research.document(document_id, scope)
        path = Path(document["original_local_reference"]).resolve()
        if not path.is_relative_to(
            (local_research.CHATBOT_ROOT / "pptx&xls").resolve()
        ):
            raise ValueError("Invalid source path")
        if (
            document["file_type"] not in {"xlsx", "xlsm"}
            or path.suffix.lower() != "." + document["file_type"]
            or path.name != document["filename"]
        ):
            raise ValueError("Invalid workbook type")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != document["content_hash"]:
            raise ValueError("Source changed")
    except (ValueError, RuntimeError, OSError) as error:
        raise HTTPException(
            status_code=409,
            detail="Workbook unavailable or changed; refresh local research",
        ) from error
    media = (
        "application/vnd.ms-excel.sheet.macroEnabled.12"
        if document["file_type"] == "xlsm"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        raw,
        media_type=media,
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(document["filename"]),
            "Cache-Control": "no-store",
            "X-Content-SHA256": document["content_hash"],
        },
    )
