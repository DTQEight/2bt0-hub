"""查询类 API 的密钥鉴权。

密钥用于影片、磁力等查询接口；获取密钥和控制类接口需要后台登录 Cookie。
密钥随 settings 表持久化，不在启动日志打印。正式集成使用 X-API-Key 请求头，
避免通过查询参数传递导致密钥进入访问日志。
"""

from __future__ import annotations

import logging
import secrets

from fastapi import HTTPException, Request

from db import get_setting, set_setting

logger = logging.getLogger("resource-hub.auth")

_SETTING_KEY = "api.key"


def get_api_key() -> str:
    """读取 API 密钥；不存在则生成一个并持久化。

    生成后只在后台「同步」页显示，不写入日志。
    """
    key = get_setting(_SETTING_KEY, "")
    if not key:
        # token_urlsafe(24) → 32 字符，熵足够，肉眼可复制
        key = secrets.token_urlsafe(24)
        set_setting(_SETTING_KEY, key)
        logger.info("已生成对外 API 密钥，请在后台「同步」页查看")
    return key


def require_api_key(request: Request) -> None:
    """校验 X-API-Key 头（或 ?key= 参数），不通过抛 401。

    既作为 FastAPI 依赖使用，也被 main.py 的全局中间件调用（全站鉴权）。
    """
    supplied = (request.headers.get("X-API-Key")
                or request.query_params.get("key") or "").strip()
    if not supplied:
        raise HTTPException(
            status_code=401,
            detail="缺少 API 密钥：请带请求头 X-API-Key（网页「同步」页或 /api/apikey 可查看）",
        )
    # compare_digest：定长比较，避免按字节提前返回泄露前缀
    if not secrets.compare_digest(supplied, get_api_key()):
        raise HTTPException(status_code=401, detail="API 密钥不正确")


# 不参与密钥校验的路径：健康检查（容器 healthcheck 依赖它）与 OpenAPI 文档。
# /api/apikey 由后台登录中间件单独保护。
_PUBLIC_API_PATHS = {"/api/health", "/api/openapi.json"}


def is_public_api_path(path: str) -> bool:
    """True = 该 API 路径无需密钥。"""
    if path in _PUBLIC_API_PATHS:
        return True
    # 文档页及其静态子资源（/api/docs、/api/docs/oauth2-redirect）
    return path == "/api/docs" or path.startswith("/api/docs/")


def api_key_for_admin(request: Request) -> dict:
    """登录后查看密钥；鉴权由 admin_auth 中间件负责。"""
    return {"api_key": get_api_key()}
