"""应用工厂与生命周期。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from pyknora.app.container import build_container
from pyknora.app.error_handlers import register_error_handlers
from pyknora.app.routers import api_router
from pyknora.settings import Settings, get_settings
from pyknora.shared.web.request_context import REQUEST_ID_HEADER, resolve_request_id


_STATIC_DIR = Path(__file__).parent / "static"


def _frontend_html(csrf_cookie: str, csrf_header: str) -> str:
    """读取 SPA 模板，替换 CSRF cookie/header 占位符后返回。"""
    template = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return template.replace("__PK_CSRF_COOKIE__", csrf_cookie).replace(
        "__PK_CSRF_HEADER__", csrf_header
    )


def _inject_csrf_scheme(app: FastAPI) -> dict:
    """在 OpenAPI schema 里注册 csrf_token security scheme + 写接口 security 提示。

    FastAPI 官方做法：启动时调用一次 app.openapi()，在返回的 dict 上修改，
    然后直接设 app.openapi_schema = 修改后的 dict。不覆盖 openapi() 方法本身。
    """
    schema = app.openapi()  # 调用 FastAPI 原始 openapi()，内部会缓存到 app.openapi_schema
    settings: Settings = app.state.settings

    # 1. 注册 csrf_token apiKey scheme → Swagger Authorize 按钮可见
    schema.setdefault("components", {}).setdefault("securitySchemes", {}).update(
        {
            "csrf_token": {
                "type": "apiKey",
                "in": "header",
                "name": settings.csrf_header_name,
                "description": "CSRF（Swagger 同源 cookie 自动带，JS 拦截器自动复制到 header）。",
            },
        }
    )

    # 2. 给所有写接口追加 csrf_token 的 security 提示（Swagger 会显示小锁图标）
    for path, methods in schema.get("paths", {}).items():
        for method, op in methods.items():
            if method.lower() in {"post", "put", "patch", "delete"} and isinstance(op, dict):
                security = op.setdefault("security", [])
                if not any("csrf_token" in s for s in security):
                    security.append({"csrf_token": []})

    # 3. 直接赋值，覆盖 FastAPI 刚才缓存的原始 schema
    app.openapi_schema = schema
    return schema


def _swagger_html(csrf_header: str, csrf_cookie: str, session_cookie: str) -> str:
    """自定义 Swagger UI HTML：注入 JS 拦截 fetch，自动从 cookie 复制 CSRF 到 header。"""
    return f"""<!DOCTYPE html>
<html>
<head>
  <title>PyKnora API - Swagger UI</title>
  <link rel="stylesheet" type="text/css" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
  <style>
    body {{ margin: 0; padding: 0; }}
    .pk-banner {{
      background: linear-gradient(135deg, #4f46e5, #7c3aed);
      color: #fff; padding: 12px 20px; font: 14px/1.5 -apple-system, sans-serif;
    }}
    .pk-banner code {{ background: rgba(255,255,255,.2); padding: 1px 6px; border-radius: 4px; }}
  </style>
</head>
<body>
  <div class="pk-banner">
    💡 Swagger 同源，cookie 自动带上。只需 <b>调一次 <code>GET /auth/csrf</code></b> → <b>调一次 <code>POST /auth/login</code></b>，
    之后所有写操作的 CSRF header 自动从 cookie 复制。
  </div>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-standalone-preset.js"></script>
  <script>
  (function() {{
    var CSRF_HEADER = {csrf_header!r};
    var CSRF_COOKIE = {csrf_cookie!r};

    function readCookie(name) {{
      var esc = name.replace(/[\\-\\.\\?\\*\\|\\{{\\}}\\[\\]\\\\\\^]/g, '\\\\$&');
      var m = document.cookie.match('(^|; )' + esc + '=([^;]*)');
      return m ? decodeURIComponent(m[2]) : '';
    }}

    // 拦截全局 fetch：写请求前自动从 cookie 把 CSRF token 复制到 header
    var _origFetch = window.fetch.bind(window);
    window.fetch = function(input, init) {{
      init = init || {{}};
      var headers = new Headers(init.headers || {{}});
      var method = (init.method || (typeof input === 'object' && input.method) || 'GET').toUpperCase();
      if (['POST','PUT','PATCH','DELETE'].indexOf(method) >= 0) {{
        if (!headers.has(CSRF_HEADER)) {{
          var token = readCookie(CSRF_COOKIE);
          if (token) headers.set(CSRF_HEADER, token);
        }}
      }}
      init.headers = headers;
      return _origFetch(input, init);
    }};
  }})();

  SwaggerUIBundle({{
    url: '/openapi.json',
    dom_id: '#swagger-ui',
    presets: [SwaggerUIBundle.presets.apis, SwaggerUIStandalonePreset],
    layout: 'BaseLayout',
    persistAuthorization: true,
  }});
  </script>
</body>
</html>"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    container = build_container(settings)
    app.state.container = container
    app.state.engine = container.engine
    app.state.session_factory = container.session_factory

    # 启动时生成一次 OpenAPI schema，注入 CSRF scheme，缓存到 app.openapi_schema
    _inject_csrf_scheme(app)

    try:
        yield
    finally:
        await container.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="PyKnora API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,  # 关掉默认 docs，自己托管
    )
    app.state.settings = settings
    register_error_handlers(app)
    app.include_router(api_router)

    # 前端静态资源：/static/styles.css / /static/api.js / /static/app.js
    # mount 在前，FastAPI 优先匹配，不会被下方 SPA fallback 兜底
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/docs", include_in_schema=False)
    async def custom_docs() -> HTMLResponse:
        settings = app.state.settings
        return HTMLResponse(
            _swagger_html(
                csrf_header=settings.csrf_header_name,
                csrf_cookie=settings.csrf_cookie_name,
                session_cookie=settings.session_cookie_name,
            )
        )

    @app.get("/", include_in_schema=False)
    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(request: Request, full_path: str = "") -> HTMLResponse:
        """SPA 前端：所有非 API/非 docs 的 GET 都返回同一 HTML，由 hash 路由处理。"""
        # /api/* 和 /docs 已由上方路由匹配，这里不处理；只放行前端 SPA
        if full_path.startswith("api/") or full_path == "openapi.json":
            from fastapi import HTTPException
            raise HTTPException(status_code=404)
        settings = request.app.state.settings
        return HTMLResponse(
            _frontend_html(
                csrf_cookie=settings.csrf_cookie_name,
                csrf_header=settings.csrf_header_name,
            )
        )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        rid = resolve_request_id(request)
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = str(rid)
        return response

    return app


app = create_app()
