"""Create the AWS resources on the Floci emulator (S3, SQS, SNS, Secrets Manager, CloudWatch Logs).

Safe to re-run. Does nothing when `aws.enabled = false` in config/settings.toml.
"""

from __future__ import annotations

from botocore.exceptions import ClientError

from src.aws.clients import aws_client
from src.aws.secrets import put_config_secret
from src.settings import AREAS, Settings


def provision(s: Settings) -> str:
    """Create every AWS resource the platform uses (idempotent). Works against Floci or real AWS."""
    if not s.aws.enabled:
        return "aws.enabled is false: nothing to do"
    s3, sqs, sns, logs = (aws_client(s, x) for x in ("s3", "sqs", "sns", "logs"))
    for area in AREAS:
        try:
            s3.create_bucket(Bucket=s.bucket(area))
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                raise
    sqs.create_queue(QueueName=s.landed_queue)
    q_alerts = sqs.create_queue(QueueName=s.alerts_queue)["QueueUrl"]
    topic = sns.create_topic(Name=s.alerts_topic)["TopicArn"]
    q_alerts_arn = sqs.get_queue_attributes(QueueUrl=q_alerts, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q_alerts_arn)
    try:
        logs.create_log_group(logGroupName=s.log_group)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceAlreadyExistsException":
            raise
    put_config_secret(s)
    return (
        f"ready on {s.aws.endpoint_url}: buckets={[s.bucket(a) for a in AREAS]} "
        f"queues=[{s.landed_queue}, {s.alerts_queue}] topic={s.alerts_topic} log_group={s.log_group} secret={s.secret_name}"
    )
