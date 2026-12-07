"""
Schemas for dynamic batch builder domain
"""

from typing import Optional

from pydantic import BaseModel, Field, field_validator


class StepFunctionEvent(BaseModel):
    """
    Step Function event schema for dynamic batch builder.
    This schema validates the input event structure for the Step Function.
    """

    full_path: str = Field(..., description="Nombre del archivo sin extensión", alias="fullPath")
    task_token: str = Field(..., description="Token de la tarea de Step Function", alias="taskToken")
    main_batch_uuid: str = Field(..., description="UUID del batch principal", alias="mainBatchUUID")
    execution_name: Optional[str] = Field(
        None,
        description="Nombre de la ejecución del step function principal",
        alias="executionName",
    )

    @field_validator("full_path")
    @classmethod
    def validate_full_path(cls, v):
        if not v or len(v.strip()) == 0:
            raise ValueError("Full path no puede estar vacío")
        return v.strip()


class Procedimiento(BaseModel):
    """
    Schema for a stored procedure in the YAML configuration.
    """

    nombre: str = Field(..., description="Nombre del stored procedure")
    descripcion: str = Field(..., description="Descripción del procedimiento")
    # Destino Redshift específico del procedimiento (Escenario C). Opcional: si no se
    # define, hereda el pipeline del proceso o ALPHA por defecto.
    pipeline: Optional[str] = Field(
        None, description="Destino Redshift específico para este procedimiento"
    )
    # ------------------------------------------------------------------
    # EMR Serverless (opt-in). Si `tipo` == "emr", el procedimiento genera un
    # estado emr-serverless:startJobRun.sync en lugar de un estado Redshift.
    # Si `tipo` no está o es "redshift", el comportamiento es el actual (Redshift).
    # Un procedimiento es Redshift O EMR, nunca ambos.
    # ------------------------------------------------------------------
    tipo: Optional[str] = Field(
        None, description="Tipo de procedimiento: 'redshift' (default) o 'emr'"
    )
    emr_target: Optional[str] = Field(
        None, description="Nombre del destino EMR Serverless (clave en EMR_TARGETS)"
    )
    entry_point: Optional[str] = Field(
        None, description="EntryPoint del job EMR (sobrescribe el del destino)"
    )
    entry_point_arguments: Optional[list[str]] = Field(
        None, description="Argumentos posicionales del entryPoint del job EMR"
    )
    spark_submit_parameters: Optional[str] = Field(
        None, description="Parámetros spark-submit del job EMR"
    )
    # Reintentos y timeout del paso EMR (opcionales; defaults en emr_retry_policy.py).
    reintentos: Optional[dict] = Field(
        None,
        description="Política de reintentos: max_reintentos, intervalo_segundos, backoff",
    )
    timeout_segundos: Optional[int] = Field(
        None, description="Tope de duración de cada intento del job EMR (0 = sin tope)"
    )


class Nivel(BaseModel):
    """
    Schema for a level in the YAML configuration.
    """

    nivel: int = Field(..., description="Número del nivel")
    descripcion: str = Field(..., description="Descripción del nivel")
    procedimientos: list[Procedimiento] = Field(
        ..., description="Lista de procedimientos"
    )


class ProcesosConfig(BaseModel):
    """
    Schema for process configuration.
    """

    niveles: list[Nivel] = Field(..., description="Lista de niveles")
    # Destino Redshift global del proceso (Escenario C). Opcional: si no se define,
    # el builder usa ALPHA por defecto, preservando el comportamiento actual.
    pipeline: Optional[str] = Field(
        None, description="Destino Redshift por defecto para todos los steps del proceso"
    )
    # Destino EMR Serverless global del proceso. Opcional: lo heredan los
    # procedimientos tipo 'emr' que no definan su propio `emr_target`.
    emr_target: Optional[str] = Field(
        None, description="Destino EMR Serverless por defecto para los steps EMR del proceso"
    )
    # Paso EMR opcional que corre entre SetVariables y el primer nivel. Mismos campos que
    # un procedimiento `tipo: emr` (step_name, entry_point, entry_point_arguments,
    # spark_submit_parameters, emr_target, reintentos, timeout_segundos).
    emr_previo: Optional[dict] = Field(
        None, description="Paso EMR previo al primer nivel (opt-in)"
    )
    # `salidas.alistamiento` (aplica, plantilla) vive dentro del bloque `salidas`, que hoy
    # no tiene modelo pydantic; su validación está en alistamiento_config.py.

    gestionar_cluster: bool = Field(
        False,
        description=(
            "Opcional. Si es true, enciende el cluster provisionado antes de las "
            "consultas y lo apaga al terminar. Ausente o false no cambia el flujo."
        ),
    )


class YAMLConfig(BaseModel):
    """
    Schema for the complete YAML file.
    """

    procesos: ProcesosConfig = Field(..., description="Configuración de procesos")


class StepFunctionDefinition(BaseModel):
    """
    Schema for Step Function definition.
    """

    Comment: str = Field(..., description="Comentario de la Step Function")
    StartAt: str = Field(..., description="Estado inicial")
    States: dict = Field(..., description="Estados de la Step Function")


class BuilderResult(BaseModel):
    """
    Schema for the builder result.
    """

    success: bool = Field(..., description="Indica si la construcción fue exitosa")
    step_function_arn: Optional[str] = Field(
        None, description="ARN de la Step Function creada"
    )
    step_function_name: Optional[str] = Field(
        None, description="Nombre de la Step Function"
    )
    error_message: Optional[str] = Field(None, description="Mensaje de error si falló")
