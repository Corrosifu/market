"""Identités et erreurs d'authentification, indépendantes des transports."""
from dataclasses import dataclass
from uuid import UUID

from market_common.roles import SERVICE_ACCOUNTS
from market_common.roles import Role as Role

ACCOUNT_ROLES = tuple(role for role in Role if role not in SERVICE_ACCOUNTS)


@dataclass(frozen=True)
class Principal:
    id: UUID
    role: Role


@dataclass(frozen=True)
class User:
    principal: Principal
    email: str
    password_hash: str


@dataclass(frozen=True)
class UserSummary:
    id: UUID
    email: str
    role: Role


def normalize_email(email: str) -> str:
    return "".join(email.split()).lower()


class InvalidCredentials(Exception):
    pass


class InvalidToken(Exception):
    pass


class HashSaturated(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__("Capacité de hachage temporairement indisponible")


class LoginThrottled(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__("Trop de tentatives")
