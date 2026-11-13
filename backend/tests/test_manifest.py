"""Тесты строгой валидации манифестов модулей."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.core.manifest import (
    FrontendManifest,
    ManifestError,
    ModuleManifest,
    compare_semver,
    load_frontend_manifest,
    load_manifest,
)


def test_manifest_minimal_valid() -> None:
    manifest = ModuleManifest.model_validate(
        {
            "id": "demo",
            "name": "Demo",
            "version": "1.2.3",
            "permissions": ["demo.read"],
        }
    )
    assert manifest.id == "demo"
    assert manifest.backend.routers == []
    assert manifest.frontend.enabled is True


def test_manifest_rejects_foreign_permission() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "permissions": ["other.read"],
            }
        )


def test_manifest_dangerous_action_must_be_declared() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "permissions": ["demo.read"],
                "dangerous_actions": ["demo.delete"],
            }
        )


def test_manifest_rejects_secret_default() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "settings": [
                    {"key": "token", "type": "secret", "default": "leak"}
                ],
            }
        )


def test_manifest_rejects_duplicate_settings() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "settings": [{"key": "host"}, {"key": "host"}],
            }
        )


def test_manifest_router_prefix_reserved() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "backend": {
                    "routers": [
                        {
                            "module": "router",
                            "prefix": "/api/audit/evil",
                        }
                    ]
                },
            }
        )


def test_manifest_short_router_requires_prefix() -> None:
    with pytest.raises(ValidationError):
        ModuleManifest.model_validate(
            {
                "id": "demo",
                "name": "Demo",
                "version": "1.0.0",
                "backend": {"router": "router"},
            }
        )


def test_manifest_id_must_match_directory(module_factory) -> None:
    module_dir = module_factory("demo")
    manifest = json.loads((module_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["id"] = "other"
    (module_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    with pytest.raises(ManifestError):
        load_manifest(module_dir)


def test_frontend_manifest_id_must_match(module_factory) -> None:
    module_dir = module_factory("demo", frontend={"enabled": True})
    frontend_dir = module_dir / "frontend"
    frontend_dir.mkdir()
    (frontend_dir / "manifest.json").write_text(
        json.dumps({"id": "other", "tab": {"id": "other", "title": "X"}}),
        encoding="utf-8",
    )
    manifest = load_manifest(module_dir)

    with pytest.raises(ManifestError):
        load_frontend_manifest(module_dir, manifest)


@pytest.mark.parametrize(
    "entry",
    ["../evil.js", "sub/index.js", "index.html", ""],
)
def test_frontend_entry_must_be_safe(entry: str) -> None:
    with pytest.raises(ValidationError):
        FrontendManifest.model_validate({"id": "demo", "entry": entry})


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("1.2.3", "1.2.3", 0),
        ("1.2.4", "1.2.3", 1),
        ("1.2.3", "1.3.0", -1),
        ("2.0.0", "10.0.0", -1),
        ("1.0.0", "1.0.0-rc.1", 1),
        ("1.0.0-rc.1", "1.0.0-beta.2", 1),
        ("1.0.0-alpha", "1.0.0-alpha.1", -1),
        ("1.0.0+build.7", "1.0.0+build.9", 0),
    ],
)
def test_compare_semver(left: str, right: str, expected: int) -> None:
    assert compare_semver(left, right) == expected
    assert compare_semver(right, left) == -expected


def test_manifest_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ManifestError):
        load_manifest(tmp_path)
