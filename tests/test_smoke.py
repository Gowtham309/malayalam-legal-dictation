"""Smoke tests verifying skeleton packages and core dependencies import cleanly."""

import importlib


def test_skeleton_packages_import_succeeds() -> None:
    """Verify every top-level application package can be imported."""
    packages = [
        "src",
        "src.domain",
        "src.ui",
        "src.ui.widgets",
        "src.ui.dialogs",
        "src.dictation",
        "src.audio",
        "src.asr",
        "src.nlp",
        "src.word",
        "src.store",
        "src.app",
    ]
    imported = [importlib.import_module(pkg) for pkg in packages]
    assert len(imported) == len(packages)
