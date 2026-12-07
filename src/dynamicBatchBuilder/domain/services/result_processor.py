"""
Result processor for handling successful results from AWS Lambda executions.
"""

import json
import logging
import re
from typing import Dict, Any, Optional

from infrastructure.dynamodb import DynamoDBClient
from infrastructure.step_function import StepFunctionClient
from ..models import ExecutionRecord, FileInfo

logger = logging.getLogger(__name__)

EXECUTION_NAME_MAX_LENGTH = 80


def _sanitize_execution_token(value: str) -> str:
    """Deja solo caracteres admitidos en el nombre de una ejecución."""
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in value)
    return cleaned.strip("-")


def build_execution_name(process_key: str, file_name: str, execution_uuid: str) -> str:
    """Nombre de la ejecución: KEY del proceso, archivo disparador y uuid."""
    process_key = _sanitize_execution_token(process_key) or "process"
    file_name = _sanitize_execution_token(file_name) or "file"
    suffix = f"-{execution_uuid}"
    prefix_budget = EXECUTION_NAME_MAX_LENGTH - len(suffix)
    if prefix_budget < 1:
        return execution_uuid[:EXECUTION_NAME_MAX_LENGTH]
    if len(process_key) + 1 >= prefix_budget:
        return f"{process_key[:prefix_budget]}{suffix}"
    file_budget = prefix_budget - len(process_key) - 1
    return f"{process_key}-{file_name[:file_budget]}{suffix}"


STATE_MACHINE_NAME_MAX_LENGTH = 80
STATE_MACHINE_UUID_LENGTH = 8


def build_step_function_name(
    prefix: str, request_id: str, execution_uuid: str
) -> str:
    """Nombre único de la Step Function hija: {prefix}-{request_id}-{uuid corto}.

    El límite de AWS es 80 caracteres. El sufijo uuid siempre se conserva
    completo; si hace falta, se recorta request_id (el id puede ser más
    largo o más corto).
    """
    request_id = _sanitize_execution_token(request_id) or "req"
    short_uuid = _sanitize_execution_token(execution_uuid)[:STATE_MACHINE_UUID_LENGTH]
    suffix = f"-{short_uuid}"
    request_budget = STATE_MACHINE_NAME_MAX_LENGTH - len(prefix) - 1 - len(suffix)
    if request_budget < 1:
        raise ValueError(
            f"Prefijo del nombre de Step Function demasiado largo: {prefix!r}"
        )
    return f"{prefix}-{request_id[:request_budget]}{suffix}"


_BARE_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_ALLOWED_EXECUTION_NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def resolve_execution_name(
    process_key: str,
    file_name: str,
    execution_uuid: str,
    received_name: Optional[str] = None,
) -> str:
    """Reutiliza el nombre del step function principal, o lo arma con la misma regla."""
    received = (received_name or "").strip()
    if (
        received
        and _ALLOWED_EXECUTION_NAME.fullmatch(received)
        and not _BARE_UUID.fullmatch(received)
    ):
        return received
    return build_execution_name(process_key, file_name, execution_uuid)


class ResultProcessor:
    """
    Result processor for handling successful results from AWS Lambda executions.
    """

    def __init__(self, db_client: DynamoDBClient, sfn_client: StepFunctionClient):
        self.db_client = db_client
        self.sfn_client = sfn_client

    def process_success(
        self,
        context,
        file_info: FileInfo,
        task_token: str,
        main_batch_uuid: str,
        step_function_arn: str,
        execution_name: str,
    ) -> Dict[str, Any]:
        """
        Processes a successful result from a Lambda execution.

        Args:
            context: Lambda context
            file_info: FileInfo object with file details
            task_token: Task token for Step Functions
            main_batch_uuid: UUID of the main batch
            step_function_arn: ARN of the Step Function
            execution_name: Nombre de la ejecución del proceso

        Returns:
            Dict[str, Any]: Lambda result
        """
        execution_record = ExecutionRecord.success(
            file_info,
            main_batch_uuid,
            context.invoked_function_arn,
            task_token,
            step_function_arn,
        )
        self.db_client.save_execution(execution_record)
        logger.info("Nombre de ejecución del proceso: %s", execution_name)
        output = {
            "message": "Procesamiento exitoso",
            "step_function_arn": step_function_arn,
            "execution_name": execution_name,
        }

        self.sfn_client.send_task_success(task_token, output)
        return {
            "statusCode": 200,
            "body": json.dumps(output),
        }
