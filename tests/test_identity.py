"""The name may change, but what installations depend on may not."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent / "custom_components"


def keys(data: dict, path: str = "") -> set[str]:
    """Return the paths of all texts."""
    found = set()
    for key, value in data.items():
        inner = f"{path}.{key}"
        found |= keys(value, inner) if isinstance(value, dict) else {inner}
    return found


def load(name: str) -> dict:
    """Read a file of the integration."""
    return json.loads((ROOT / "well_management" / name).read_text("utf-8"))


def test_domain_stays() -> None:
    manifest = load("manifest.json")
    assert manifest["domain"] == "well_management"
    assert manifest["name"] == "Zapny Well"


@pytest.mark.parametrize("language", ["en", "sk"])
def test_translations_are_complete(language: str) -> None:
    assert keys(load(f"translations/{language}.json")) == keys(load("strings.json"))
