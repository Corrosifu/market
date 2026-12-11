"""Journaux JSON, une ligne par événement, corrélés avec le span OpenTelemetry courant."""
from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime

from opentelemetry.trace import format_trace_id, get_current_span

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)


def get_trace_id() -> str | None:
    """Lit le span courant, avec le contexte manuel comme repli hors traçage."""
    context = get_current_span().get_span_context()
    if context.is_valid:
        return format_trace_id(context.trace_id)
    return trace_id_var.get()


def set_trace_id(trace_id: str | None) -> Token[str | None]:
    """Pose le `trace_id` courant ; le jeton rendu permet de restaurer la valeur précédente (`trace_id_var.reset`)."""
    return trace_id_var.set(trace_id)


@contextmanager
def trace_id_context(trace_id: str | None) -> Iterator[None]:
    """Pose le `trace_id` le temps du bloc, puis restaure la valeur précédente."""
    token = trace_id_var.set(trace_id)
    try:
        yield
    finally:
        trace_id_var.reset(token)


class JsonFormatter(logging.Formatter):
    """Formate un enregistrement en un objet JSON sur une seule ligne."""

    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": get_trace_id(),
        }
        for field in ("method", "route", "status", "duration_ms"):
            if field in record.__dict__:
                event[field] = record.__dict__[field]
        if record.exc_info:
            event["exc_info"] = self.formatException(record.exc_info)
        # json.dumps échappe les retours à la ligne : une trace d'exception reste sur une seule ligne.
        return json.dumps(event, ensure_ascii=False, default=str)


def configure_logging(service_name: str, level: str | int = "INFO") -> None:
    """Installe un seul gestionnaire JSON sur la sortie standard du logger racine.

    Idempotente : un nouvel appel remplace le gestionnaire JSON existant au lieu d'en ajouter un second.
    """
    root = logging.getLogger()
    for existing in [h for h in root.handlers if isinstance(h.formatter, JsonFormatter)]:
        root.removeHandler(existing)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service_name))
    root.addHandler(handler)
    root.setLevel(level.upper() if isinstance(level, str) else level)
    # Les clients HTTP journalisent l'URL complète (chemin et requête) à l'INFO : la ligne par requête de
    # l'intergiciel porte déjà la route modèle, on ne garde que les avertissements de ces bibliothèques.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def configure_uvicorn_logging() -> None:
    """Redirige les événements du serveur Uvicorn vers le JSON et coupe son journal d'accès.

    uvicorn installe ses propres gestionnaires texte, sans propagation, avant de charger l'application : on les
    retire au chargement de l'application. L'intergiciel HTTP émet ses propres événements d'accès.
    """
    for name in UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = name != "uvicorn.access"
    logging.getLogger("uvicorn.access").disabled = True
