"""Mirror run-ledger lines into CloudWatch Logs (one log stream per tenant)."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from src.aws.clients import aws_client

if TYPE_CHECKING:
    from src.settings import Settings

logger = logging.getLogger(__name__)
_ready: set[tuple[str, str]] = set()


def emit(s: Settings, tenant: str | None, message: str) -> None:
    stream = tenant or "platform"
    try:
        logs = aws_client(s, "logs")
        if (s.log_group, stream) not in _ready:
            for fn, kwargs in (
                (logs.create_log_group, {"logGroupName": s.log_group}),
                (logs.create_log_stream, {"logGroupName": s.log_group, "logStreamName": stream}),
            ):
                try:
                    fn(**kwargs)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                        raise
            _ready.add((s.log_group, stream))
        logs.put_log_events(
            logGroupName=s.log_group,
            logStreamName=stream,
            logEvents=[{"timestamp": int(time.time() * 1000), "message": message}],
        )
    except Exception as exc:
        logger.warning("log not sent: %s", exc)
