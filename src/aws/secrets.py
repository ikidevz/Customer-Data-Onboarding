"""Secrets Manager holds the masking salt and the dummy DB passwords (never in the repository)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError
from pydantic import SecretStr

from src.aws.clients import aws_client
from src.exceptions import ConfigError

if TYPE_CHECKING:
    from src.settings import Settings

SECRET_KEYS = ("masking_salt", "db_password", "role_password")


def put_config_secret(s: Settings) -> None:
    sm = aws_client(s, "secretsmanager")
    body = json.dumps({k: getattr(s, k).get_secret_value() for k in SECRET_KEYS})
    try:
        sm.create_secret(Name=s.secret_name, SecretString=body)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceExistsException":
            raise
        sm.put_secret_value(SecretId=s.secret_name, SecretString=body)


def apply_secrets(s: Settings) -> None:
    sm = aws_client(s, "secretsmanager")
    try:
        value = json.loads(sm.get_secret_value(SecretId=s.secret_name)["SecretString"])
    except ClientError as exc:
        raise ConfigError(
            f"aws.use_secrets is on but secret {s.secret_name!r} is missing - run `python3 onboard.py aws bootstrap`"
        ) from exc
    for key in SECRET_KEYS:
        if key in value:
            setattr(s, key, SecretStr(value[key]))
