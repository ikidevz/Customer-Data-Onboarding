"""Best-effort alerts (SNS) and landed-file events (SQS). A failure here never stops the pipeline."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from src.aws.clients import aws_client

if TYPE_CHECKING:
    from src.settings import Settings

logger = logging.getLogger(__name__)
_cache: dict[str, str] = {}


def _warn(msg: str) -> None:
    logger.warning(msg)


def _topic_arn(s: Settings) -> str:
    if s.alerts_topic not in _cache:
        _cache[s.alerts_topic] = aws_client(s, "sns").create_topic(Name=s.alerts_topic)["TopicArn"]
    return _cache[s.alerts_topic]


def _queue_url(s: Settings, name: str) -> str:
    if name not in _cache:
        _cache[name] = aws_client(s, "sqs").create_queue(QueueName=name)["QueueUrl"]
    return _cache[name]


def alert(s: Settings, kind: str, tenant: str | None, detail: dict[str, Any]) -> None:
    """kind: quarantined_file | drift_blocked | drift_needs_approval | unresolved_file | standard_violation"""
    if not s.aws.enabled:
        return
    try:
        aws_client(s, "sns").publish(
            TopicArn=_topic_arn(s),
            Subject=f"[{s.environment}] {kind} {tenant or ''}".strip()[:100],
            Message=json.dumps({"kind": kind, "tenant": tenant, **detail}, default=str),
        )
    except Exception as exc:
        _warn(f"alert not sent ({kind}): {exc}")


def file_landed(s: Settings, tenant: str, file_id: int, file_name: str, uri: str) -> None:
    if not s.aws.enabled:
        return
    try:
        aws_client(s, "sqs").send_message(
            QueueUrl=_queue_url(s, s.landed_queue),
            MessageBody=json.dumps(
                {"event": "file_landed", "tenant": tenant, "file_id": file_id, "file_name": file_name, "uri": uri}
            ),
        )
    except Exception as exc:
        _warn(f"landed event not sent for {file_name}: {exc}")


def drain_queue(s: Settings, name: str, max_messages: int = 100) -> list[dict[str, Any]]:
    """Read (and delete) messages. Used by tests and the demo to show what the alerts looked like."""
    sqs = aws_client(s, "sqs")
    url = _queue_url(s, name)
    out: list[dict[str, Any]] = []
    while len(out) < max_messages:
        resp = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=0)
        msgs = resp.get("Messages", [])
        if not msgs:
            break
        for m in msgs:
            body = json.loads(m["Body"])
            if isinstance(body, dict) and "Message" in body and "TopicArn" in body:  # SNS -> SQS envelope
                body = json.loads(body["Message"])
            out.append(body)
            sqs.delete_message(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])
    return out
