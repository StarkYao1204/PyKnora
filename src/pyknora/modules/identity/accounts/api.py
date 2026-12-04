"""HTTP 控制器：/auth/*。

登录成功下发会话 Cookie 并轮换 CSRF；CSRF 用 double-submit（Cookie 值 + 请求
头比对），Cookie 命名与属性见 settings。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from pyknora.contracts.common import Ack, ApiResponse, CsrfView
from pyknora.contracts.identity import AuthPrincipal, LoginInput, SessionView, UserView
from pyknora.modules.identity.accounts.schemas import ChangePasswordInput
from pyknora.modules.identity.accounts.service import IdentityService
from pyknora.settings import Settings
from pyknora.shared.security.csrf import generate_csrf_token
from pyknora.shared.web.dependencies import (
    current_principal,
    get_identity,
    get_settings,
    require_csrf,
)
from pyknora.shared.web.request_context import request_id_of

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=settings.session_cookie_httponly,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path=settings.session_cookie_path,
    )


def _set_csrf_cookie(response: Response, settings: Settings, token: str) -> None:
    # CSRF cookie 必须 Non-HttpOnly：前端 JS 需要读它再塞进 X-CSRF-Token header
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=token,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path=settings.session_cookie_path,
    )


def _clear_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.session_cookie_name, path=settings.session_cookie_path)
    response.delete_cookie(settings.csrf_cookie_name, path=settings.session_cookie_path)


def _client_ip(request: Request) -> str:
    """Use the ASGI peer address after the server applies its trusted proxy policy."""
    return request.client.host if request.client else "unknown"


@router.get("/csrf", response_model=ApiResponse[CsrfView])
async def get_csrf(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApiResponse[CsrfView]:
    token = generate_csrf_token()
    _set_csrf_cookie(response, settings, token)
    return ApiResponse(data=CsrfView(csrf_token=token), request_id=request_id_of(request))


@router.post("/login", response_model=ApiResponse[SessionView])
async def login(
    request: Request,
    response: Response,
    body: LoginInput,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[SessionView]:
    result = await identity.login(body.username, body.password, _client_ip(request))
    csrf_token = generate_csrf_token()
    _set_session_cookie(response, settings, result.session_token)
    _set_csrf_cookie(response, settings, csrf_token)
    return ApiResponse(
        data=SessionView(user=result.user, expires_at=result.expires_at, csrf_token=csrf_token),
        request_id=request_id_of(request),
    )


@router.post("/logout", response_model=ApiResponse[Ack])
async def logout(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    token = request.cookies.get(settings.session_cookie_name)
    await identity.logout(token)
    _clear_cookies(response, settings)
    return ApiResponse(data=Ack(), request_id=request_id_of(request))


@router.get("/me", response_model=ApiResponse[UserView])
async def me(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    identity: Annotated[IdentityService, Depends(get_identity)],
) -> ApiResponse[UserView]:
    token = request.cookies.get(settings.session_cookie_name)
    user = await identity.get_user(token)
    return ApiResponse(data=user, request_id=request_id_of(request))


@router.post("/change-password", response_model=ApiResponse[Ack])
async def change_password(
    request: Request,
    body: ChangePasswordInput,
    principal: Annotated[AuthPrincipal, Depends(current_principal)],
    identity: Annotated[IdentityService, Depends(get_identity)],
    _: Annotated[None, Depends(require_csrf)],
) -> ApiResponse[Ack]:
    await identity.change_password(
        principal.user_id,
        body.current_password.get_secret_value(),
        body.new_password.get_secret_value(),
    )
    return ApiResponse(data=Ack(), request_id=request_id_of(request))
