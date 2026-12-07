"""
Pide encender o apagar un cluster de Redshift y cierra la espera cuando EventBridge
avisa que el cambio de estado terminó.

La Step Function no espera en esta Lambda. Guarda el task token en DynamoDB y sigue
bloqueada en ese estado hasta que llega el evento del cluster, igual que las consultas.
"""

import json
import logging
import os
import re

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

PAUSE_COMPLETED_EVENT = "REDSHIFT-EVENT-3619"
PAUSE_STARTED_EVENT = "REDSHIFT-EVENT-3618"
TARGET_STATUS = {"resume": "available", "pause": "paused"}
IN_PROGRESS_STATUS = {"resume": "resuming", "pause": "pausing"}
OPPOSITE_IN_PROGRESS = {"resume": "pausing", "pause": "resuming"}


def lambda_handler(event, context):
    """Despacha la petición de la Step Function, SNS o EventBridge."""
    logger.info("Evento recibido: %s", event)
    records = event.get("Records") or []
    source = str(records[0].get("eventSource") or records[0].get("EventSource") or "").lower() if records else ""
    if source == "aws:sqs":
        return {"results": [_handle_sqs_record(record) for record in records]}
    if source == "aws:sns":
        return {"results": [_handle_cluster_event(_event_from_sns(record)) for record in records]}
    if event.get("source") == "aws.redshift":
        return _handle_cluster_event(event)
    return _request_power_change(event)


def _request_power_change(event):
    action = str(event.get("action") or "").strip().lower()
    cluster_id = str(event.get("clusterIdentifier") or "").strip()
    assume_role_arn = str(event.get("assumeRoleArn") or "").strip()
    if action not in TARGET_STATUS:
        raise ValueError(f"action invalida: {action}. Use resume o pause.")
    if not cluster_id:
        raise ValueError("clusterIdentifier es obligatorio.")

    client = _redshift_client(assume_role_arn)
    status = _status(client, cluster_id)
    if status == TARGET_STATUS[action]:
        logger.info("Cluster %s ya está %s", cluster_id, status)
        return {"pending": False, "status": status, "clusterIdentifier": cluster_id, "action": action}

    if status not in {IN_PROGRESS_STATUS[action], OPPOSITE_IN_PROGRESS[action]}:
        operation = client.resume_cluster if action == "resume" else client.pause_cluster
        _invoke(operation, cluster_id)

    logger.info("Cluster %s queda pendiente. action=%s status=%s", cluster_id, action, status)
    return {"pending": True, "status": status, "clusterIdentifier": cluster_id, "action": action}


def _handle_cluster_event(event):
    detail = event.get("detail") or {}
    cluster_id = _cluster_id(detail)
    outcome = _terminal_outcome(detail)
    if not cluster_id:
        logger.info("Evento de cluster ignorado. detail=%s", detail)
        return {"ignored": True}

    table = boto3.resource("dynamodb").Table(os.environ["MAIN_BATCH_EVENT_TABLE"])
    pending = _pending_items(table, cluster_id)
    if outcome is None and pending:
        outcome = _observed_terminal_status(pending[0])
    if outcome is None:
        logger.info("Evento de cluster ignorado. detail=%s", detail)
        return {"ignored": True, "clusterIdentifier": cluster_id}
    logger.info("Cluster %s outcome=%s pendientes=%s", cluster_id, outcome, len(pending))

    completed = 0
    for item in pending:
        desired = TARGET_STATUS[item["action"]]
        if outcome not in {desired, "failed"}:
            _continue_toward_target(item)
            continue
        if not _delete_pending(table, item):
            continue
        if outcome == "failed":
            _callback_failure(item, detail)
        else:
            _callback_success(item, outcome)
        completed += 1
    return {"clusterIdentifier": cluster_id, "outcome": outcome, "completed": completed}


def _sqs_body(record):
    try:
        body = json.loads(record.get("body") or "{}")
    except json.JSONDecodeError:
        return {"Message": record.get("body") or ""}
    return body if isinstance(body, dict) else {"Message": str(body)}


def _handle_sqs_record(record):
    """La cola recibe el sobre de SNS: la confirmación de la suscripción o el aviso de Redshift."""
    body = _sqs_body(record)
    if body.get("Type") == "SubscriptionConfirmation":
        return _confirm_subscription(body)
    return _handle_cluster_event(_event_from_sns({"Sns": {"Message": body.get("Message") or ""}}))


def _confirm_subscription(body):
    """El topic está en otra cuenta, así que SNS pide confirmar desde la cola."""
    topic_arn = str(body.get("TopicArn") or "")
    token = str(body.get("Token") or "")
    allowed = {arn.strip() for arn in os.environ.get("CLUSTER_EVENT_TOPIC_ARNS", "").split(",") if arn.strip()}
    if not token or topic_arn not in allowed:
        logger.warning("Confirmación de suscripción ignorada. topic=%s", topic_arn)
        return {"confirmed": False, "topicArn": topic_arn}

    region = topic_arn.split(":")[3]
    # El token prueba la propiedad del endpoint: SNS acepta la confirmación sin firma,
    # por eso no se necesita ningún permiso sns:ConfirmSubscription en el topic.
    client = boto3.client("sns", region_name=region, config=Config(signature_version=UNSIGNED))
    try:
        client.confirm_subscription(
            TopicArn=topic_arn,
            Token=token,
            AuthenticateOnUnsubscribe="false",
        )
    except ClientError as exc:
        logger.error("No se pudo confirmar la suscripción de %s: %s", topic_arn, exc)
        return {"confirmed": False, "topicArn": topic_arn}
    logger.info("Suscripción confirmada para el topic %s", topic_arn)
    return {"confirmed": True, "topicArn": topic_arn}


def _event_from_sns(record):
    """El pause terminado llega por SNS, no por EventBridge."""
    raw = str((record.get("Sns") or {}).get("Message") or "")
    payload = {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            payload = parsed
    except json.JSONDecodeError:
        payload = {}

    message = str(
        payload.get("Event Message") or payload.get("Message") or payload.get("EventMessage") or raw
    )
    event_id = str(payload.get("Event ID") or payload.get("EventID") or payload.get("EventId") or "")
    if not event_id:
        link = f"{payload.get('Identifier Link', '')} {payload.get('About this Event', '')} {message}"
        match = re.search(r"REDSHIFT-EVENT-\d+", link, re.IGNORECASE)
        event_id = match.group(0) if match else ""
    cluster_id = str(payload.get("Resource") or payload.get("SourceIdentifier") or "").strip()
    if not cluster_id:
        named = re.search(r"cluster\s+([A-Za-z0-9-]+)\s+", message, re.IGNORECASE)
        cluster_id = named.group(1) if named else ""
    return {
        "source": "aws.redshift",
        "detail": {
            "EventID": event_id,
            "Message": message,
            "Severity": payload.get("Severity") or "",
            "SourceIdentifier": cluster_id,
        },
    }


def _terminal_outcome(detail):
    event_id = str(detail.get("EventID") or detail.get("EventId") or detail.get("Event ID") or "").upper()
    message = str(detail.get("Message") or detail.get("Event Message") or detail.get("EventMessage") or "").lower()
    severity = str(detail.get("Severity") or "").upper()

    if event_id == PAUSE_STARTED_EVENT or "pause operation started" in message:
        return None
    if "resume operation started" in message or "resume started" in message:
        return None
    if event_id == PAUSE_COMPLETED_EVENT or "successfully paused" in message:
        return "paused"
    if "successfully resumed" in message or "was resumed" in message:
        return "available"
    if severity == "ERROR" and ("pause" in message or "resume" in message):
        return "failed"
    return None


def _cluster_id(detail):
    cluster_id = str(detail.get("SourceIdentifier") or detail.get("sourceIdentifier") or "").strip()
    if cluster_id:
        return cluster_id
    source_arn = str(detail.get("SourceArn") or "")
    if ":cluster:" in source_arn:
        return source_arn.rsplit(":cluster:", 1)[-1]
    return ""


def _pending_items(table, cluster_id):
    items = []
    query = {
        "KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk)",
        "ExpressionAttributeValues": {
            ":pk": "ClusterPower",
            ":sk": f"{cluster_id}#",
        },
    }
    while True:
        response = table.query(**query)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return items
        query["ExclusiveStartKey"] = last_key


def _delete_pending(table, item) -> bool:
    try:
        table.delete_item(
            Key={"PK": item["PK"], "SK": item["SK"]},
            ConditionExpression="attribute_exists(PK)",
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def _continue_toward_target(item):
    """El cluster llegó al estado contrario. Se pide el cambio y el token sigue esperando."""
    action = item["action"]
    cluster_id = item["clusterIdentifier"]
    client = _redshift_client(str(item.get("assumeRoleArn") or ""))
    operation = client.resume_cluster if action == "resume" else client.pause_cluster
    logger.info("Cluster %s llegó al estado contrario. Se solicita %s", cluster_id, action)
    _invoke(operation, cluster_id)


def _callback_success(item, status):
    _callback(
        item,
        success=True,
        output={"status": status, "clusterIdentifier": item["clusterIdentifier"], "action": item["action"]},
    )


def _callback_failure(item, detail):
    message = str(detail.get("Message") or "Fallo al cambiar el estado del cluster")
    _callback(item, success=False, error="ClusterPowerChangeFailed", cause=message[:32768])


def _callback(item, success, output=None, error="", cause=""):
    client = boto3.client("stepfunctions")
    token = item["taskToken"]
    try:
        if success:
            client.send_task_success(taskToken=token, output=_json(output))
        else:
            client.send_task_failure(taskToken=token, error=error[:256], cause=cause)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"}:
            logger.info("Task token ya no está vigente: %s", code)
            return
        raise


def _json(payload):
    return json.dumps(payload)


def _redshift_client(assume_role_arn: str):
    if not assume_role_arn:
        return boto3.client("redshift")
    credentials = boto3.client("sts").assume_role(
        RoleArn=assume_role_arn,
        RoleSessionName="fwdynbtch-cluster-power",
    )["Credentials"]
    return boto3.client(
        "redshift",
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
    )


def _invoke(operation, cluster_id: str) -> None:
    try:
        operation(ClusterIdentifier=cluster_id)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "InvalidClusterState":
            logger.info("Cluster %s ya estaba en transición: %s", cluster_id, exc)
            return
        raise


def _observed_terminal_status(item):
    """Si el texto del evento no basta, el estado real del cluster cierra la espera."""
    try:
        client = _redshift_client(str(item.get("assumeRoleArn") or ""))
        status = _status(client, item["clusterIdentifier"])
    except ClientError as exc:
        logger.info("No se pudo consultar el cluster %s: %s", item.get("clusterIdentifier"), exc)
        return None
    if status in {"paused", "available"}:
        return status
    return None


def _status(client, cluster_id: str) -> str:
    response = client.describe_clusters(ClusterIdentifier=cluster_id)
    status = response["Clusters"][0]["ClusterStatus"]
    logger.info("Cluster %s status=%s", cluster_id, status)
    return status
