"""Authenticated workbook delivery must preserve original bytes and scope."""

import hashlib
import pytest
from app.auth import cognito_auth
from app.services import local_research


def test_workbook_requires_authentication(test_client):
    assert test_client.get("/chat/documents/" + "a" * 64).status_code == 401


@pytest.fixture
def workbook(test_client, tmp_path, mocker):
    path = tmp_path / "pptx&xls/APH/model.xlsm"
    path.parent.mkdir(parents=True)
    raw = b"PK synthetic macro-enabled workbook bytes; never executed"
    path.write_bytes(raw)
    info = {
        "filename": path.name,
        "file_type": "xlsm",
        "content_hash": hashlib.sha256(raw).hexdigest(),
        "original_local_reference": str(path),
        "fund": "grad",
    }
    mocker.patch.object(local_research, "configured", return_value=tmp_path)
    mocker.patch.object(local_research, "CHATBOT_ROOT", tmp_path)
    get = mocker.patch.object(local_research, "document", return_value=info)
    test_client.app.dependency_overrides[cognito_auth] = lambda: {"sub": "local-test"}
    try:
        yield raw, info, get
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


def test_original_workbook_bytes_are_downloaded_without_execution(
    test_client, workbook
):
    raw, info, get = workbook
    response = test_client.get("/chat/documents/" + "a" * 64 + "?fund=grad")
    assert response.status_code == 200 and response.content == raw
    assert "attachment;" in response.headers["content-disposition"]
    assert "model.xlsm" in response.headers["content-disposition"]
    assert response.headers["x-content-sha256"] == info["content_hash"]
    assert response.headers["cache-control"] == "no-store"
    get.assert_called_once_with("a" * 64, "grad")


def test_other_fund_invalid_identifier_and_changed_bytes_are_rejected(
    test_client, workbook
):
    raw, info, get = workbook
    assert (
        test_client.get("/chat/documents/" + "a" * 64 + "?fund=quant").status_code
        == 404
    )
    get.assert_not_called()
    assert test_client.get("/chat/documents/not-a-path").status_code == 404
    get.assert_not_called()
    info["content_hash"] = "0" * 64
    assert (
        test_client.get("/chat/documents/" + "a" * 64 + "?fund=grad").status_code == 409
    )


def test_disabled_local_mode_does_not_serve_files(test_client, workbook, mocker):
    from fastapi import HTTPException
    from app.services import chatbot_documents

    mocker.patch.object(local_research, "configured", return_value=None)
    mocker.patch.object(
        chatbot_documents, "stream_download", side_effect=HTTPException(status_code=404)
    )
    assert test_client.get("/chat/documents/" + "a" * 64).status_code == 404
    workbook[2].assert_not_called()
