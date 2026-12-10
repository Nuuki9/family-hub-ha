"""Basic package/asset checks; not a replacement for real HA/hassfest tests."""

import ast
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/family_hub"


def main():
    for path in COMPONENT.rglob("*.py"):
        ast.parse(path.read_text(), filename=str(path))
    for path in COMPONENT.rglob("*.json"):
        json.loads(path.read_text())
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    assert manifest["domain"] == COMPONENT.name
    assert manifest["config_flow"] is True and (COMPONENT / "config_flow.py").exists()
    assert json.loads((COMPONENT / "strings.json").read_text()) == json.loads(
        (COMPONENT / "translations/en.json").read_text()
    )
    assert (ROOT / "hacs.json").exists()
    for asset in ("core/storage.sql", "contracts/homework-import-v1.schema.json",
                  "contracts/sparx-snapshot-v1.schema.json", "contracts/edulink-todo-v1.schema.json",
                  "services.yaml"):
        assert (COMPONENT / asset).is_file(), asset
    print("Static package Python/JSON assets and basic layout valid; HA runtime tests are a separate check.")


if __name__ == "__main__":
    main()
