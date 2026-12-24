"""Shared validation for model Chat Completions base URLs."""

from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import urlsplit


_MAX_URL_LENGTH = 2048


def _is_loopback(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_model_base_url(base_url: str, *, allow_empty: bool = True) -> str:
    """Validate a base URL and reject remote plaintext HTTP endpoints."""
    if not isinstance(base_url, str):
        raise ValueError("Model endpoint URL must be a string")
    value = base_url.rstrip("/")
    if not value:
        if allow_empty:
            return ""
        raise ValueError("A model endpoint URL is required")
    if len(value) > _MAX_URL_LENGTH or any(character.isspace() for character in value):
        raise ValueError("Model endpoint URL must be at most 2048 characters without whitespace")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        port = parts.port
    except ValueError as error:
        raise ValueError("Model endpoint URL is invalid") from error
    if (parts.scheme not in ("http", "https") or not hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("Model endpoint URL must be HTTP(S) without credentials, query or fragment")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Model endpoint URL has an invalid port")
    if parts.scheme == "http" and not _is_loopback(hostname):
        raise ValueError(
            "Remote model endpoints must use HTTPS; HTTP is allowed only for loopback hosts "
            "such as 127.0.0.1, ::1, or localhost"
        )
    return value
