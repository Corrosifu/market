"""Connexion, vérification des jetons et annuaire des utilisateurs."""
from typing import Annotated, Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from market_auth.adapters.tokens import RsaTokens
from market_auth.application.login import LoginService, Passwords, Users
from market_auth.domain.identity import (
    ACCOUNT_ROLES,
    HashSaturated,
    InvalidCredentials,
    InvalidToken,
    LoginThrottled,
    Principal,
    Role,
    User,
    normalize_email,
)
from market_common.roles import ADMINS, has_role
from pydantic import BaseModel, Field, SecretStr

router = APIRouter()
bearer = HTTPBearer(auto_error=False)


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    errors = [{key: value for key, value in error.items() if key not in {"input", "ctx"}}
              for error in cast(RequestValidationError, exc).errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)},
                        headers={"Cache-Control": "no-store"})


class LoginInput(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)


class LoginOutput(BaseModel):
    access_token: str


class UserOutput(BaseModel):
    id: UUID
    email: str
    role: Role


class UsersOutput(BaseModel):
    items: list[UserOutput]


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=12, max_length=1024)
    role: Role


class RoleAssignment(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: Role


def login_service(request: Request) -> LoginService:
    return cast(LoginService, request.app.state.login)


def token_service(request: Request) -> RsaTokens:
    return cast(RsaTokens, request.app.state.tokens)


def password_service(request: Request) -> Passwords:
    return cast(Passwords, request.app.state.passwords)


def user_repository(request: Request) -> Users:
    return cast(Users, request.app.state.users)


async def verified_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    tokens: Annotated[RsaTokens, Depends(token_service)],
) -> Principal:
    try:
        if credentials is None:
            raise InvalidToken
        return tokens.verify(credentials.credentials)
    except InvalidToken:
        raise HTTPException(401, "Jeton invalide", headers={"WWW-Authenticate": "Bearer"}) from None


async def require_admin(principal: Annotated[Principal, Depends(verified_principal)]) -> None:
    if not has_role(principal.role, ADMINS):
        raise HTTPException(403, "Accès réservé aux administrateurs")


@router.post("/v1/auth/login", response_model=LoginOutput, responses={401: {}, 429: {}, 503: {}})
async def login(
    body: LoginInput, response: Response, service: Annotated[LoginService, Depends(login_service)],
) -> LoginOutput:
    headers = {"Cache-Control": "no-store"}
    try:
        token = await service.login(body.email, body.password.get_secret_value())
    except InvalidCredentials:
        raise HTTPException(401, "Identifiants invalides", headers=headers) from None
    except LoginThrottled as exc:
        headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(429, "Trop de tentatives", headers=headers) from None
    except HashSaturated as exc:
        headers["Retry-After"] = str(exc.retry_after)
        raise HTTPException(503, "Authentification temporairement indisponible", headers=headers) from None
    response.headers.update(headers)
    return LoginOutput(access_token=token)


@router.get("/.well-known/jwks.json")
async def jwks(tokens: Annotated[RsaTokens, Depends(token_service)]) -> dict[str, list[dict[str, Any]]]:
    return tokens.jwks()


@router.get("/v1/auth/verify", status_code=204, responses={401: {}})
async def verify(principal: Annotated[Principal, Depends(verified_principal)]) -> Response:
    return Response(status_code=204, headers={
        "X-User-Id": str(principal.id), "X-User-Role": principal.role.value, "Cache-Control": "no-store",
    })


@router.get("/v1/auth/users", dependencies=[Depends(require_admin)], responses={401: {}, 403: {}})
async def list_users(response: Response, users: Annotated[Users, Depends(user_repository)]) -> UsersOutput:
    response.headers["Cache-Control"] = "no-store"
    return UsersOutput(items=[
        UserOutput(id=user.id, email=user.email, role=user.role) for user in await users.list_users()
    ])


def _account_role(role: Role) -> Role:
    # Les comptes techniques ne se créent pas par l'API : ils ne se connectent pas à l'interface.
    if role not in ACCOUNT_ROLES:
        raise HTTPException(422, "Rôle non attribuable à un compte utilisateur")
    return role


@router.post("/v1/auth/users", dependencies=[Depends(require_admin)], status_code=201,
             responses={401: {}, 403: {}, 409: {}, 422: {}})
async def create_user(
    body: UserCreate, response: Response, users: Annotated[Users, Depends(user_repository)],
    passwords: Annotated[Passwords, Depends(password_service)],
) -> UserOutput:
    """Crée un utilisateur (mot de passe haché, rôle parmi les rôles de comptes)."""
    response.headers["Cache-Control"] = "no-store"
    email = normalize_email(body.email)
    role = _account_role(body.role)
    if email.count("@") != 1 or email.startswith("@") or email.endswith("@"):
        raise HTTPException(422, "Adresse e-mail invalide")
    user = User(Principal(uuid5(NAMESPACE_URL, "market:" + email), role), email,
                await passwords.hash(body.password.get_secret_value()))
    if not await users.create(user):
        raise HTTPException(409, "Adresse déjà utilisée")
    return UserOutput(id=user.principal.id, email=email, role=role)


@router.post("/v1/auth/roles", dependencies=[Depends(require_admin)],
             responses={401: {}, 403: {}, 404: {}, 409: {}, 422: {}})
async def assign_role(
    body: RoleAssignment, response: Response, principal: Annotated[Principal, Depends(verified_principal)],
    users: Annotated[Users, Depends(user_repository)],
) -> UserOutput:
    """Attribue un rôle à un utilisateur existant (un administrateur ne change pas son propre rôle)."""
    response.headers["Cache-Control"] = "no-store"
    email = normalize_email(body.email)
    role = _account_role(body.role)
    target = await users.by_email(email)
    if target is None:
        raise HTTPException(404, "Utilisateur inconnu")
    if target.principal.id == principal.id:
        raise HTTPException(409, "Un administrateur ne modifie pas son propre rôle")
    await users.set_role(email, role)
    return UserOutput(id=target.principal.id, email=email, role=role)
