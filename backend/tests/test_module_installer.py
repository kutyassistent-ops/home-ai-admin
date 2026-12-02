"""Тесты установщика модулей: ZIP, staging, шаблон и удаление."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from backend.core import module_installer
from backend.core.config import settings
from backend.core.errors import AppError
from backend.core.manifest import ModuleManifest, load_manifest
from backend.core.module_registry import LoadedModule, ModuleRegistry


def _manifest(module_id: str, **overrides) -> str:
    data = {
        "id": module_id,
        "name": module_id.title(),
        "version": "1.0.0",
        "permissions": [f"{module_id}.read"],
        "backend": {},
        "frontend": {"enabled": False},
    }
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False)


def _archive(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.fixture
def installed_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "installed"
    monkeypatch.setattr(settings, "installed_modules_dir", target)
    return target


def _loaded(module_id: str, *, path: Path, source: str = "installed") -> LoadedModule:
    return LoadedModule(
        manifest=ModuleManifest.model_validate(
            {
                "id": module_id,
                "name": module_id.title(),
                "version": "1.0.0",
                "permissions": [f"{module_id}.read"],
            }
        ),
        path=str(path),
        source=source,
    )


def test_stage_and_commit_archive(installed_dir: Path) -> None:
    registry = ModuleRegistry()
    data = _archive(
        {
            "zip_demo/manifest.json": _manifest("zip_demo"),
            "zip_demo/backend/__init__.py": "",
            "zip_demo/README.md": "demo",
        }
    )

    staged = module_installer.stage_archive(
        data, "zip_demo.zip", module_registry=registry
    )
    assert staged.module_id == "zip_demo"
    assert staged.path.is_dir()
    assert staged.path.parent.parent == installed_dir / ".staging"

    result = module_installer.commit_staged(
        staged.token,
        expected_module_id="zip_demo",
        expected_manifest_sha256=staged.manifest_sha256,
    )
    target = installed_dir / "zip_demo"
    assert target.is_dir()
    assert result["restart_required"] is True
    assert not (installed_dir / ".staging" / staged.token).exists()
    assert module_installer.pending_restart()["module_id"] == "zip_demo"


def test_zip_slip_is_rejected(installed_dir: Path) -> None:
    data = _archive(
        {
            "manifest.json": _manifest("slip_demo"),
            "../evil.txt": "bad",
        }
    )
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "slip.zip", module_registry=ModuleRegistry()
        )
    assert error.value.code == "MODULE_ARCHIVE_PATH"


def test_absolute_path_is_rejected(installed_dir: Path) -> None:
    data = _archive(
        {
            "manifest.json": _manifest("abs_demo"),
            "/etc/passwd": "bad",
        }
    )
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "abs.zip", module_registry=ModuleRegistry()
        )
    assert error.value.code == "MODULE_ARCHIVE_PATH"


def test_manifest_must_be_at_archive_root(installed_dir: Path) -> None:
    data = _archive({"README.md": "no manifest"})
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "empty.zip", module_registry=ModuleRegistry()
        )
    assert error.value.code == "MODULE_MANIFEST_MISSING"


def test_single_wrapper_directory_is_stripped(installed_dir: Path) -> None:
    data = _archive(
        {
            "wrapped/manifest.json": _manifest("wrapped_demo"),
            "wrapped/backend/__init__.py": "",
        }
    )
    staged = module_installer.stage_archive(
        data, "wrapped.zip", module_registry=ModuleRegistry()
    )
    assert staged.module_id == "wrapped_demo"


def test_frontend_tab_requires_built_bundle(installed_dir: Path) -> None:
    data = _archive(
        {
            "manifest.json": _manifest(
                "tab_demo",
                frontend={"enabled": True},
            ),
            "frontend/manifest.json": json.dumps(
                {
                    "id": "tab_demo",
                    "tab": {"id": "tab_demo", "title": "Tab"},
                    "entry": "index.js",
                }
            ),
        }
    )
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "tab.zip", module_registry=ModuleRegistry()
        )
    assert error.value.code == "MODULE_FRONTEND_MISSING"


def test_duplicate_module_id_is_rejected(installed_dir: Path) -> None:
    registry = ModuleRegistry()
    registry.register(_loaded("dup_demo", path=installed_dir / "dup_demo"))
    data = _archive({"manifest.json": _manifest("dup_demo")})
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "dup.zip", module_registry=registry
        )
    assert error.value.code == "CONFLICT"


def test_python_syntax_is_checked(installed_dir: Path) -> None:
    data = _archive(
        {
            "manifest.json": _manifest("syntax_demo"),
            "backend/broken.py": "def broken(:\n    pass\n",
        }
    )
    with pytest.raises(AppError) as error:
        module_installer.stage_archive(
            data, "syntax.zip", module_registry=ModuleRegistry()
        )
    assert error.value.code == "MODULE_PYTHON_INVALID"


def test_commit_rejects_changed_manifest(installed_dir: Path) -> None:
    staged = module_installer.stage_archive(
        _archive({"manifest.json": _manifest("change_demo")}),
        "change.zip",
        module_registry=ModuleRegistry(),
    )
    (staged.path / "manifest.json").write_text(
        _manifest("change_demo", version="2.0.0"), encoding="utf-8"
    )
    with pytest.raises(AppError) as error:
        module_installer.commit_staged(
            staged.token,
            expected_module_id="change_demo",
            expected_manifest_sha256=staged.manifest_sha256,
        )
    assert error.value.code == "MODULE_STAGING_MISMATCH"


def test_scaffold_creates_loadable_module(installed_dir: Path) -> None:
    result = module_installer.create_scaffold(
        module_id="scaffold_demo",
        name="Scaffold Demo",
        description="Тестовый каркас",
        module_registry=ModuleRegistry(),
    )
    target = installed_dir / "scaffold_demo"
    assert result["restart_required"] is True
    assert target.is_dir()
    manifest = load_manifest(target)
    assert manifest.id == "scaffold_demo"
    assert (target / "backend" / "router.py").is_file()
    assert (target / "frontend" / "dist" / "index.js").is_file()
    assert (target / "frontend" / "manifest.json").is_file()
    assert module_installer.pending_restart()["action"] == "scaffold"


def test_uninstall_rejects_builtin_module(installed_dir: Path) -> None:
    registry = ModuleRegistry()
    registry.register(
        _loaded("builtin_demo", path=installed_dir / "builtin_demo", source="builtin")
    )
    with pytest.raises(AppError) as error:
        module_installer.uninstall("builtin_demo", module_registry=registry)
    assert error.value.code == "MODULE_BUILTIN_PROTECTED"


def test_uninstall_moves_installed_module_to_trash(installed_dir: Path) -> None:
    module_installer.create_scaffold(
        module_id="remove_demo",
        name="Remove Demo",
        module_registry=ModuleRegistry(),
    )
    target = installed_dir / "remove_demo"
    registry = ModuleRegistry()
    registry.register(_loaded("remove_demo", path=target))

    result = module_installer.uninstall("remove_demo", module_registry=registry)
    assert result["restart_required"] is True
    assert not target.exists()
    assert (installed_dir / ".trash").is_dir()
    assert any((installed_dir / ".trash").iterdir())
