from fastapi import APIRouter, Response, status

from app.api.deps import SESSION_COOKIE, AuthDep, ClientAccountsDep, CurrentUser, OrgsDep
from app.api.schemas import (
    ChangeConfirmIn,
    ChangeRequestIn,
    ClientAccountOut,
    ClientSignupIn,
    CompanyOut,
    LoginIn,
    MeOut,
    ResetIn,
    ResetRequestIn,
    SignupIn,
)
from app.config import settings
from app.domain.entities import User

router = APIRouter()


def start_session(response: Response, auth: AuthDep, user: User) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        auth.issue_token(user),
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.public_base_url.startswith("https"),
    )


@router.get("/registry/unp/{unp}")
def lookup_unp(unp: str, orgs: OrgsDep) -> CompanyOut:
    company = orgs.lookup_unp(unp)
    return CompanyOut(name=company.name, address=company.address)


@router.post("/auth/signup", status_code=status.HTTP_204_NO_CONTENT)
def signup(body: SignupIn, response: Response, orgs: OrgsDep, auth: AuthDep) -> None:
    start_session(response, auth, orgs.signup(**body.model_dump()))


@router.post("/auth/client/signup", status_code=status.HTTP_201_CREATED)
def client_signup(
    body: ClientSignupIn, response: Response, client_accounts: ClientAccountsDep, auth: AuthDep
) -> ClientAccountOut:
    user = client_accounts.signup(**body.model_dump())
    start_session(response, auth, user)
    return ClientAccountOut.model_validate(user)


@router.post("/auth/client/login", status_code=status.HTTP_204_NO_CONTENT)
def client_login(body: LoginIn, response: Response, client_accounts: ClientAccountsDep, auth: AuthDep) -> None:
    start_session(response, auth, client_accounts.login(body.email, body.password))


@router.post("/auth/login", status_code=status.HTTP_204_NO_CONTENT)
def login(body: LoginIn, response: Response, auth: AuthDep) -> None:
    start_session(response, auth, auth.login(body.email, body.password))


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE)


@router.get("/auth/me")
def me(user: CurrentUser) -> MeOut:
    return MeOut.model_validate(user)


@router.post("/auth/reset-request", status_code=status.HTTP_204_NO_CONTENT)
def reset_request(body: ResetRequestIn, auth: AuthDep) -> None:
    auth.request_reset(body.email)


@router.post("/auth/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset(body: ResetIn, auth: AuthDep) -> None:
    auth.reset(body.token, body.password)


@router.post("/auth/change-request", status_code=status.HTTP_204_NO_CONTENT)
def change_request(body: ChangeRequestIn, user: CurrentUser, auth: AuthDep) -> None:
    auth.request_change(user, body.current_password, body.email, body.password)


@router.post("/auth/change", status_code=status.HTTP_204_NO_CONTENT)
def change(body: ChangeConfirmIn, auth: AuthDep) -> None:
    auth.confirm_change(body.token)
