import argparse
import importlib
import sys
from collections.abc import Sequence

from market_batch.common.settings import Settings

STAGES = ("raw", "staging", "curated", "consumption", "catalog")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Exécute une étape du lakehouse Market.")
    parser.add_argument("stage", choices=STAGES)
    args = parser.parse_args(argv)
    module_name = f"market_batch.{args.stage}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
        print(f"Étape {args.stage} ignorée : le module {module_name} est absent.", file=sys.stderr)
        return

    module.run(Settings.from_env())


if __name__ == "__main__":
    main()
