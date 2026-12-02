"""Exporte le contrat OpenAPI sans lancer les lectures."""
import json
from pathlib import Path

from market_dashboard_api.main import app


def export(path: Path | None = None) -> None:
    path = path or Path(__file__).resolve().parents[4] / "contracts/openapi/dashboard.json"
    path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    export()
