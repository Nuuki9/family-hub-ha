"""Exercise a normalised import against a local DB, without connecting to HA."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.family_hub.core.store import HomeworkStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("envelope", type=Path)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--child-name", required=True)
    parser.add_argument("--create", action="store_true", help="Explicitly allow first-time database creation")
    args = parser.parse_args()
    envelope = json.loads(args.envelope.read_text())
    store = HomeworkStore(args.database, instance_id=args.instance_id, create=args.create)
    try:
        child = envelope["binding"]["childId"]
        store.register_child(child, args.child_name)
        result = store.import_envelope(envelope)
        print(json.dumps({**result, "storedAssignments": len(store.list_assignments(child_id=child)),
                          "inputReadAt": envelope["readAt"], "networkRequests": 0}, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
