"""Export JSON Schemas from the canonical Pydantic contract models."""

import json
from pathlib import Path

from contracts import Profile, ResumeTask, TaskEvent


ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {
    "profile.schema.json": Profile,
    "task.schema.json": ResumeTask,
    "event.schema.json": TaskEvent,
}


def main() -> None:
    target = ROOT / "contracts"
    target.mkdir(exist_ok=True)
    for name, model in SCHEMAS.items():
        (target / name).write_text(
            json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
