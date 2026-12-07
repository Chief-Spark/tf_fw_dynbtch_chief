"""
Step Function client for starting executions
"""
import json
import logging

import boto3

from config.config import settings
from domain.models import FileInfo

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


class StepFunctionClient:
    """Step Function client for starting executions"""

    def __init__(self):
        self.client = boto3.client("stepfunctions", region_name=settings.aws_region)

    def start_execution(self, file_info: FileInfo, main_batch_uuid: str) -> str:
        """Inicia una ejecución de Step Function"""
        sfn_input = {
            "fullPath": file_info.key,
            "mainBatchUUID": main_batch_uuid,
        }

        execution_name = build_execution_name(
            file_info.product_id, file_info.name_without_extension, main_batch_uuid
        )
        logger.info("Nombre de ejecución: %s", execution_name)

        response = self.client.start_execution(
            stateMachineArn=settings.step_function_arn,
            name=execution_name,
            input=json.dumps(sfn_input),
        )

        execution_arn = response["executionArn"]
        logger.info("Step Function iniciada: %s", execution_arn)
        return execution_arn
