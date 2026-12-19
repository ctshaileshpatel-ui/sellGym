"""Shared SlowAPI rate limiter instance for FastAPI routers."""
from __future__ import annotations

from fastapi import Request
from slowapi import Limiter

from app.client_ip import client_ip_from_request


def get_real_ip(request: Request) -> str:
    """Rate-limit key: client IP via common proxy/CDN headers, else the socket."""
    return client_ip_from_request(request) or "unknown"


limiter = Limiter(key_func=get_real_ip, default_limits=["200/minute"])
