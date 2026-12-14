"""Build a runtime-only Beanstalk bundle from the reviewed working tree.

No Git staging, AWS calls, migrations, tests, dotenv files, local feedback, or
research artifacts are included. The separate manifest pins every packaged byte.
"""

import argparse
import ast
import hashlib
import json
from pathlib import Path
import zipfile


def build(root: Path, output: Path) -> dict:
    root = root.resolve()
    application = root / "app"
    if application.is_symlink() or not application.is_dir():
        raise ValueError("app must be a real directory")
    if any(path.is_symlink() for path in application.rglob("*")):
        raise ValueError("Application symlinks are not allowed in deployment bundles")
    paths = sorted(application.rglob("*.py")) + [
        root / "Procfile",
        root / "requirements.txt",
    ]
    knowledge_dir = application / "knowledge"
    if (application / "services/chatbot_knowledge.py").is_file():
        # Import only the offline loader; no app startup or cloud dependencies.
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "knowledge_assets", application / "services/chatbot_knowledge.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.documents()  # Missing/oversized assets fail packaging.
        paths += [knowledge_dir / name for name in module.FILES]
    files = {}
    contents = {}
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or unsafe runtime file: {path.name}")
        name = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        if path.suffix == ".py":
            ast.parse(raw, filename=name)
        contents[name] = raw
        files[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    if not any(name.startswith("app/") for name in files):
        raise ValueError("Empty application")
    if contents["Procfile"].decode().strip() != (
        "web: python -m uvicorn app.main:app --host=0.0.0.0 --port=5000"
    ):
        raise ValueError("Review the changed Procfile before packaging")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, raw in sorted(contents.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, raw)
    return {
        "version": 1,
        "bundle_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "files": files,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = build(args.root, args.output)
    path = args.output.with_suffix(".manifest.json")
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(
        json.dumps(
            {"files": len(manifest["files"]), "sha256": manifest["bundle_sha256"]}
        )
    )


if __name__ == "__main__":
    main()
