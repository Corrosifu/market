"""Export hors ligne, sans réécriture du contrat pendant les tests."""
import json
from pathlib import Path

from market_inventory.main import create_app


def export(path: Path | None = None) -> None:
    path = path or Path(__file__).resolve().parents[4] / "contracts/openapi/inventory.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


if __name__ == "__main__":
    export()
