"""Lire des valeurs locales en donnant la priorité à l'environnement."""
import os
import re
from collections.abc import Sequence
from pathlib import Path

from data.demo.errors import DatasetError


def local_settings(names: Sequence[str], dotenv: Path) -> dict[str, str]:
    settings = {key: os.environ[key] for key in names if key in os.environ}
    if len(settings) == len(names):
        return settings
    try:
        lines = dotenv.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return settings
    except (OSError, UnicodeError):
        raise DatasetError("Impossible de charger la configuration locale.") from None
    for line in lines:
        name, separator, value = re.sub(r"^export\s+", "", line.lstrip()).partition("=")
        name = name.rstrip()
        if not separator or name not in names or name in settings:
            continue
        value = value.strip()
        if value.startswith(("'", '"')):
            quoted = re.fullmatch(r"""'([^']*)'\s*(?:#.*)?|"([^"]*)"\s*(?:#.*)?""", value)
            if quoted is None:
                raise DatasetError(f"Configuration locale invalide pour {name}.")
            value = next(group for group in quoted.groups() if group is not None)
        else:
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].rstrip()
        settings[name] = value
    return settings
