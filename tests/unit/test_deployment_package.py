import zipfile

import pytest

from scripts.package_deployment import build


def runtime(tmp_path):
    root = tmp_path / "source"
    (root / "app").mkdir(parents=True)
    (root / "app/main.py").write_text("app = None\n")
    (root / "Procfile").write_text(
        "web: python -m uvicorn app.main:app --host=0.0.0.0 --port=5000\n"
    )
    (root / "requirements.txt").write_text("fastapi==0.121.3\n")
    return root


def test_private_and_untracked_runtime_files_are_handled_safely(tmp_path):
    root = runtime(tmp_path)
    for name in [".env", "feedback.sqlite3", "research.docx", "uvicorn.log"]:
        (root / name).write_text("PRIVATE")
    (root / "app/new_native_module.py").write_text("value = 1\n")
    (root / "app/.env").write_text("PRIVATE")
    output = tmp_path / "application.zip"
    first = build(root, output)
    with zipfile.ZipFile(output) as bundle:
        assert set(bundle.namelist()) == {
            "app/main.py",
            "app/new_native_module.py",
            "Procfile",
            "requirements.txt",
        }
        assert all(b"PRIVATE" not in bundle.read(n) for n in bundle.namelist())
    assert build(root, output) == first


def test_application_symlink_cannot_exfiltrate_an_external_file(tmp_path):
    root = runtime(tmp_path)
    secret = tmp_path / "external_secret.py"
    secret.write_text("PRIVATE")
    (root / "app/linked.py").symlink_to(secret)
    with pytest.raises(ValueError, match="symlinks"):
        build(root, tmp_path / "application.zip")


def test_changed_startup_command_requires_review(tmp_path):
    root = runtime(tmp_path)
    (root / "Procfile").write_text("web: run-migrations && uvicorn app.main:app\n")
    with pytest.raises(ValueError, match="Procfile"):
        build(root, tmp_path / "application.zip")


def test_real_bundle_includes_only_allowlisted_markdown(tmp_path):
    from pathlib import Path
    from app.services import chatbot_knowledge as k

    root = Path(__file__).resolve().parents[2]
    output = tmp_path / "application.zip"
    manifest = build(root, output)
    expected = {"app/knowledge/" + name for name in k.FILES}
    with zipfile.ZipFile(output) as bundle:
        names = set(bundle.namelist())
        assert {n for n in names if n.endswith(".md")} == expected
        for name in expected:
            assert bundle.read(name) == (root / name).read_bytes()
            assert name in manifest["files"]
        assert not any("README" in name or ".env" in name for name in names)
