import hashlib
import json
from unittest.mock import MagicMock

from botocore.exceptions import ClientError
import pytest
from app.auth import cognito_auth
from app.services import chatbot_documents as documents


@pytest.fixture
def original(test_client, mocker):
    raw = b"PK original bytes, macros never executed"
    key = "originals/grad/research/model.xlsm"
    content_hash = hashlib.sha256(raw).hexdigest()
    source_id = hashlib.sha256(
        json.dumps([key, content_hash], sort_keys=True).encode()
    ).hexdigest()
    row = {
        "document_key": key,
        "s3_bucket": documents.BUCKET,
        "s3_key": key,
        "s3_etag": "a" * 32,
        "s3_version_id": None,
        "document_metadata": {
            "source_id": source_id,
            "content_hash": content_hash,
            "file_type": "xlsm",
            "fund": "grad",
            "document_scope": "fund",
            "source_bytes": len(raw),
        },
    }
    connection = mocker.patch.object(
        documents.engine, "connect"
    ).return_value.__enter__.return_value

    def results(*args):
        value = (
            [row]
            if "SELECT s.*" in str(args[0])
            else [{"fund": "grad", "scope": "fund"}]
        )
        return MagicMock(**{"mappings.return_value": value})

    connection.execute.side_effect = results
    client = mocker.patch.object(documents, "s3_client").return_value
    client.head_object.return_value = {
        "ETag": '"' + "a" * 32 + '"',
        "ContentLength": len(raw),
    }
    client.get_object.return_value = {"Body": MagicMock()}
    client.get_object.return_value["Body"].iter_chunks.return_value = iter([raw])
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "existing-authenticated-user"
    }
    try:
        yield source_id, row, client, connection, raw
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


def test_existing_signed_in_user_needs_no_new_groups(test_client, original):
    source_id, _, client, _, _ = original
    response = test_client.get(f"/chat/documents/{source_id}")
    assert response.status_code == 200
    assert response.content == original[4]
    assert response.headers["cache-control"] == "no-store"
    params = client.get_object.call_args.kwargs
    assert params["ExpectedBucketOwner"] == documents.ACCOUNT
    assert params["Bucket"] == documents.BUCKET


def test_stream_proxy_preserves_bytes_and_closes_s3_body(test_client, original):
    source_id, _, client, _, raw = original
    response = test_client.get(f"/chat/documents/{source_id}")
    assert response.status_code == 200 and response.content == raw
    assert "attachment" in response.headers["content-disposition"]
    client.get_object.return_value["Body"].close.assert_called()
    assert client.get_object.call_args.kwargs["IfMatch"] == '"' + "a" * 32 + '"'


@pytest.mark.parametrize("kind", ["pdf", "pptx", "xlsx", "xlsm", "docx"])
def test_all_original_formats_are_streamed(test_client, original, kind):
    _, row, client, _, _ = original
    key = "originals/grad/research/source." + kind
    row["s3_key"] = row["document_key"] = key
    row["document_metadata"]["file_type"] = kind
    source_id = hashlib.sha256(
        json.dumps(
            [key, row["document_metadata"]["content_hash"]], sort_keys=True
        ).encode()
    ).hexdigest()
    row["document_metadata"]["source_id"] = source_id
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 200
    assert (
        client.get_object.call_args.kwargs["ResponseContentType"]
        == documents.TYPES[kind]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("s3_bucket", "another-private-bucket"),
        ("s3_key", "originals/../../secret.pdf"),
        ("document_key", "another-document"),
    ],
)
def test_database_records_cannot_authorize_arbitrary_s3_access(
    test_client, original, field, value
):
    source_id, row, client, _, _ = original
    row[field] = value
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 404
    client.head_object.assert_not_called()
    client.get_object.assert_not_called()


def test_fund_filter_never_establishes_document_authorization(test_client, original):
    source_id, _, client, connection, _ = original
    # A valid user is authorized under the existing all-fund app model. Selection
    # may narrow a result, but cannot turn an unassigned record into an allowed one.
    assert (
        test_client.get(f"/chat/documents/{source_id}?fund=undergrad").status_code
        == 404
    )
    connection.execute.side_effect = [
        MagicMock(**{"mappings.return_value": [original[1]]}),
        MagicMock(**{"mappings.return_value": [{"fund": None, "scope": "unassigned"}]}),
    ]
    assert (
        test_client.get(f"/chat/documents/{source_id}?fund=all_funds").status_code
        == 404
    )
    client.head_object.assert_not_called()


@pytest.mark.parametrize("results", [[], [{"placeholder": 1}, {"placeholder": 2}]])
def test_missing_or_colliding_identifiers_fail_before_s3(
    test_client, original, results
):
    source_id, _, client, connection, _ = original
    connection.execute.return_value.mappings.return_value = results
    connection.execute.side_effect = None
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 404
    client.get_object.assert_not_called()


def test_stale_or_missing_s3_object_is_never_streamed(test_client, original):
    source_id, row, client, _, _ = original
    row["s3_etag"] = "local"
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 409
    client.get_object.assert_not_called()
    row["s3_etag"] = "a" * 32
    client.head_object.side_effect = ClientError(
        {"Error": {"Code": "412", "Message": "private diagnostic"}}, "HeadObject"
    )
    response = test_client.get(f"/chat/documents/{source_id}")
    assert response.status_code == 409 and "private diagnostic" not in response.text
    client.get_object.assert_not_called()


def test_unauthenticated_proxy_cannot_read_s3(test_client):
    assert test_client.get("/chat/documents/" + "a" * 64).status_code == 401


@pytest.mark.parametrize(
    "field,value", [("source_id", "0" * 64), ("content_hash", "0" * 64)]
)
def test_unverified_source_identity_cannot_reach_s3(
    test_client, original, field, value
):
    source_id, row, client, _, _ = original
    row["document_metadata"][field] = value
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 409
    client.head_object.assert_not_called()
    client.get_object.assert_not_called()


def test_version_is_bound_to_both_s3_requests(test_client, original):
    source_id, row, client, _, _ = original
    row["s3_version_id"] = "indexed-version"
    assert test_client.get(f"/chat/documents/{source_id}").status_code == 200
    assert client.head_object.call_args.kwargs["VersionId"] == "indexed-version"
    assert client.get_object.call_args.kwargs["VersionId"] == "indexed-version"


def test_change_between_head_and_get_is_rejected(test_client, original):
    source_id, _, client, _, _ = original
    client.get_object.side_effect = ClientError(
        {"Error": {"Code": "PreconditionFailed", "Message": "private"}}, "GetObject"
    )
    response = test_client.get(f"/chat/documents/{source_id}")
    assert response.status_code == 409 and "private" not in response.text


@pytest.mark.parametrize(
    "length,status", [(0, 413), (25 * 1024 * 1024 + 1, 413), (1, 409)]
)
def test_invalid_original_size_cannot_stream(test_client, original, length, status):
    source_id, row, client, _, _ = original
    if status == 413:
        row["document_metadata"].pop("source_bytes")
    client.head_object.return_value["ContentLength"] = length
    assert test_client.get(f"/chat/documents/{source_id}").status_code == status
    client.get_object.assert_not_called()
