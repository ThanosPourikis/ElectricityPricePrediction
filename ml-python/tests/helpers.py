"""Shared test helpers."""

from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures"
SYNTHETIC = FIXTURES / "entsoe" / "synthetic"
OPENMETEO = FIXTURES / "openmeteo"
REPO_ROOT = TESTS_DIR.parent.parent
