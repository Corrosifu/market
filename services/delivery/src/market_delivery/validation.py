"""Chaînes d'entrée compatibles avec TEXT PostgreSQL, sans caractère nul."""
from typing import Annotated

from pydantic import Field

HUB_ID_MAX_LENGTH = 64
NoNulText = Annotated[str, Field(pattern=r"^[^\u0000]*$")]
