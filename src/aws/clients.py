"""boto3 client factory. One client per (service, endpoint, region, key) for the life of the process."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config

if TYPE_CHECKING:
    from src.settings import Settings

_CLIENTS: dict[tuple[str, str, str, str], Any] = {}

_CONFIG = Config(
    retries={"max_attempts": 5, "mode": "standard"},
    s3={"addressing_style": "path"},  # path-style addressing is required by emulators on localhost
    connect_timeout=5,
    read_timeout=30,
)


def aws_client(settings: Settings, service: str) -> Any:
    """Return a cached boto3 client for `service`, pointed at `aws.endpoint_url` (Floci locally, AWS when blank-able)."""
    a = settings.aws
    key = (service, a.endpoint_url, a.region, a.access_key_id)
    if key not in _CLIENTS:
        _CLIENTS[key] = boto3.client(  # type: ignore[call-overload]  # service is a runtime string, so the typed overloads cannot match
            service,
            endpoint_url=a.endpoint_url or None,
            region_name=a.region,
            aws_access_key_id=a.access_key_id,
            aws_secret_access_key=a.secret_access_key.get_secret_value(),
            config=_CONFIG,
        )
    return _CLIENTS[key]


def clear_client_cache() -> None:
    _CLIENTS.clear()
