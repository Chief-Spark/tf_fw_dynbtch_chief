"""
EMR Serverless Target Resolver.

Este módulo centraliza la resolución del destino EMR Serverless (aplicación ya
existente, referenciada por ID/ARN) al que debe enviarse un job batch mediante
`emr-serverless:startJobRun`.

Diseño retrocompatible (mismo criterio que redshift_target_resolver):
- Si la variable de entorno EMR_TARGETS_JSON está presente y no vacía, se usa como
  registro de destinos EMR.
- Si NO está presente/está vacía, el registro queda vacío y NINGÚN YAML puede usar
  pasos EMR. Esto preserva el comportamiento actual: sin configuración EMR el framework
  se comporta exactamente como antes (solo Redshift/Glue).

La aplicación EMR Serverless y su execution role YA existen (los crea otro repo/equipo);
aquí solo se referencian por `application_id` y `execution_role_arn`.

Cross-account: si un destino define `assume_role_arn`, el Task state lleva el campo
`Credentials.RoleArn` (ver build_task_credentials) para operar una aplicación EMR en
otra cuenta AWS. Campos opcionales adicionales por destino: `tags`,
`cloudwatch_logging_enabled`, `s3_log_uri`, `glue_catalog_id`.

Resolución del destino para un procedimiento (en orden de prioridad):
  1. `emr_target` definido a nivel de procedimiento (por-step).
  2. `emr_target` definido a nivel de proceso (global del YAML).
  3. Nombre de destino por defecto DEFAULT_TARGET_NAME, si existe en el registro.

El job es de tipo entryPoint (Spark): se construye `JobDriver.sparkSubmit` con
`entryPoint`, `entryPointArguments` y `sparkSubmitParameters`.
"""

import json
import logging
import re

from config.config import settings

logger = logging.getLogger(__name__)

# Nombre del destino por defecto cuando el YAML no especifica `emr_target`.
DEFAULT_TARGET_NAME = "DEFAULT"


class EMRTargetError(Exception):
    """Error al resolver o validar un destino EMR Serverless."""


def _normalize_registry(raw: dict) -> dict:
    """
    Normaliza las claves del registro a MAYÚSCULAS para que la resolución del
    `emr_target` sea case-insensitive (igual criterio que el resolver Redshift).
    """
    return {str(name).upper(): cfg for name, cfg in raw.items()}


def load_target_registry() -> dict:
    """
    Carga el registro de destinos EMR Serverless desde EMR_TARGETS.

    Returns:
        dict: mapa {NOMBRE_MAYUS: config_dict}. Vacío si no hay EMR configurado.
    """
    raw_json = (settings.emr_targets_json or "").strip()
    if not raw_json:
        logger.info("EMR_TARGETS no configurado; no hay destinos EMR disponibles.")
        return {}

    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise EMRTargetError(f"EMR_TARGETS no es un JSON válido: {exc}") from exc

    if not isinstance(parsed, dict) or not parsed:
        raise EMRTargetError(
            "EMR_TARGETS debe ser un objeto JSON no vacío (mapa de destinos)."
        )

    registry = _normalize_registry(parsed)
    logger.info("EMR_TARGETS cargado; destinos: %s", list(registry.keys()))
    return registry


def resolve_target_name(step_target, process_target) -> str:
    """
    Resuelve el nombre del destino EMR según la prioridad definida.

    Args:
        step_target: valor de `emr_target` a nivel de procedimiento (o None).
        process_target: valor de `emr_target` a nivel de proceso (o None).

    Returns:
        str: nombre del destino en MAYÚSCULAS.
    """
    chosen = step_target or process_target or DEFAULT_TARGET_NAME
    return str(chosen).strip().upper()


PLACEHOLDER_PATTERN = re.compile(r"\{\{|\}\}|\{([a-z_]+)\}")


def render_entry_point_arguments(arguments: list | None, context: dict) -> list | None:
    """
    Sustituye placeholders `{nombre}` en `entry_point_arguments` con datos de la corrida.

    El job EMR necesita saber qué procesar y esos datos cambian en cada ejecución
    (equivalente a los 6 parámetros que reciben los stored procedures de Redshift).
    Reglas:
      - Solo se reconocen `{minusculas_y_guion_bajo}`: un JSON como `{"a": 1}` no se toca.
      - Un placeholder desconocido falla en el build (protege de typos).
      - `{{` y `}}` producen llaves literales `{` y `}`.
      - Cada argumento sigue siendo UN elemento de la lista (no pasa por shell).

    Args:
        arguments (list | None): `entry_point_arguments` del YAML.
        context (dict): placeholders disponibles y su valor.

    Raises:
        EMRTargetError: si un argumento no es texto o usa un placeholder desconocido.
    """
    if not arguments:
        return arguments

    def _render(arg):
        if not isinstance(arg, str):
            raise EMRTargetError(
                f"'entry_point_arguments' solo admite texto, se recibió {arg!r}."
            )

        def _sub(match):
            token = match.group(0)
            if token == "{{":
                return "{"
            if token == "}}":
                return "}"
            name = match.group(1)
            if name not in context:
                raise EMRTargetError(
                    f"Placeholder desconocido '{{{name}}}' en entry_point_arguments. "
                    f"Disponibles: {sorted(context)}"
                )
            return str(context[name])

        return PLACEHOLDER_PATTERN.sub(_sub, arg)

    return [_render(arg) for arg in arguments]


def _resolve_value(step_value, target_value, default=None):
    """Devuelve el primer valor no vacío entre step (YAML) y target (registro)."""
    if step_value is not None and str(step_value).strip() != "":
        return step_value
    if target_value is not None and str(target_value).strip() != "":
        return target_value
    return default


def build_emr_arguments(
    registry: dict,
    target_name: str,
    entry_point: str | None,
    entry_point_arguments: list | None,
    spark_submit_parameters: str | None,
    execution_name: str | None = None,
) -> dict:
    """
    Construye los Arguments para emr-serverless:startJobRun según el destino.

    El destino aporta los valores por defecto (application_id, execution_role_arn,
    entry_point, spark_submit_parameters). El procedimiento del YAML puede
    sobrescribir entry_point, entry_point_arguments y spark_submit_parameters.

    Args:
        registry (dict): registro de destinos EMR ya normalizado.
        target_name (str): nombre del destino resuelto (MAYÚSCULAS).
        entry_point (str | None): entryPoint del job (sobrescribe el del destino).
        entry_point_arguments (list | None): argumentos posicionales del entryPoint.
        spark_submit_parameters (str | None): parámetros spark-submit.
        execution_name (str | None): nombre legible de la ejecución del job.

    Returns:
        dict: Arguments para el estado emr-serverless:startJobRun de Step Functions.
    """
    target = registry.get(target_name)
    if target is None:
        raise EMRTargetError(
            f"El destino EMR '{target_name}' no existe en el registro. "
            f"Destinos disponibles: {sorted(registry.keys())}"
        )

    application_id = _resolve_value(None, target.get("application_id"))
    execution_role_arn = _resolve_value(None, target.get("execution_role_arn"))

    if not application_id:
        raise EMRTargetError(
            f"El destino EMR '{target_name}' no define 'application_id'."
        )
    if not execution_role_arn:
        raise EMRTargetError(
            f"El destino EMR '{target_name}' no define 'execution_role_arn'."
        )

    resolved_entry_point = _resolve_value(entry_point, target.get("entry_point"))
    if not resolved_entry_point:
        raise EMRTargetError(
            f"No se definió 'entry_point' para el destino EMR '{target_name}' "
            f"ni en el procedimiento del YAML."
        )

    resolved_spark_params = _resolve_value(
        spark_submit_parameters, target.get("spark_submit_parameters"), default=""
    )

    spark_submit: dict = {"EntryPoint": resolved_entry_point}
    if entry_point_arguments:
        spark_submit["EntryPointArguments"] = entry_point_arguments
    if resolved_spark_params:
        spark_submit["SparkSubmitParameters"] = resolved_spark_params

    arguments: dict = {
        "ApplicationId": application_id,
        "ExecutionRoleArn": execution_role_arn,
        "JobDriver": {"SparkSubmit": spark_submit},
    }

    if execution_name:
        arguments["Name"] = execution_name

    # Tags del job (ej. AppID/CostString exigidos por la organización).
    tags = target.get("tags")
    if isinstance(tags, dict) and tags:
        arguments["Tags"] = {str(k): str(v) for k, v in tags.items()}

    configuration_overrides = _build_configuration_overrides(target)
    if configuration_overrides:
        arguments["ConfigurationOverrides"] = configuration_overrides

    return arguments


def build_task_credentials(registry: dict, target_name: str) -> dict | None:
    """
    Devuelve el bloque `Credentials` del Task state para destinos cross-account.

    `Credentials` NO forma parte de `Arguments` (que se envían a la API de EMR): es un
    campo propio del Task state, hermano de `Resource` y `Arguments`. Step Functions
    asume ese rol (en la cuenta donde vive la aplicación EMR) antes de invocar
    startJobRun y también para el polling del patrón `.sync`.

    Returns:
        dict | None: {"RoleArn": ...} si el destino define `assume_role_arn`;
        None si es same-account (sin cambios respecto al comportamiento actual).
    """
    target = registry.get(target_name) or {}
    assume_role_arn = (target.get("assume_role_arn") or "").strip()
    return {"RoleArn": assume_role_arn} if assume_role_arn else None


def _build_configuration_overrides(target: dict) -> dict:
    """
    Construye ConfigurationOverrides opcionales a partir del destino.

    Campos soportados (todos opcionales):
      - managed_persistence_enabled (bool): logs persistidos y administrados por EMR.
      - cloudwatch_logging_enabled (bool): logs SPARK_DRIVER/SPARK_EXECUTOR a CloudWatch.
      - s3_log_uri (str): destino S3 de logs del job.
      - glue_catalog_id (str): cuenta dueña del Glue Data Catalog (catálogo cross-account).
    """
    overrides: dict = {}

    monitoring: dict = {}
    # Logs persistidos y administrados por EMR (no requieren permisos S3/CloudWatch
    # adicionales en el execution role). Es la configuración del PoC cross-account.
    if target.get("managed_persistence_enabled"):
        monitoring["ManagedPersistenceMonitoringConfiguration"] = {"Enabled": True}
    if target.get("cloudwatch_logging_enabled"):
        monitoring["CloudWatchLoggingConfiguration"] = {
            "Enabled": True,
            "LogTypes": {
                "SPARK_DRIVER": ["STDOUT", "STDERR"],
                "SPARK_EXECUTOR": ["STDOUT", "STDERR"],
            },
        }
    s3_log_uri = (target.get("s3_log_uri") or "").strip()
    if s3_log_uri:
        monitoring["S3MonitoringConfiguration"] = {"LogUri": s3_log_uri}
    if monitoring:
        overrides["MonitoringConfiguration"] = monitoring

    glue_catalog_id = str(target.get("glue_catalog_id") or "").strip()
    if glue_catalog_id:
        overrides["ApplicationConfiguration"] = [
            {
                "Classification": "hive-site",
                "Properties": {"hive.metastore.glue.catalogid": glue_catalog_id},
            },
            {
                "Classification": "spark-defaults",
                "Properties": {
                    "spark.hadoop.hive.metastore.client.factory.class": (
                        "com.amazonaws.glue.catalog.metastore."
                        "AWSGlueDataCatalogHiveClientFactory"
                    ),
                    "spark.hadoop.hive.metastore.glue.catalogid": glue_catalog_id,
                    # Igual que el job de referencia (tf_trnsctn_nsghts_btch).
                    "spark.hadoop.aws.glue.catalog.separator": "/",
                },
            },
        ]

    return overrides
