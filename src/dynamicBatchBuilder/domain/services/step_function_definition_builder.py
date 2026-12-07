"""
Step Function Definition Builder
"""

import logging
import json
import re

from config.config import settings
from domain.models import FileInfo
from domain.constants import (
    GLUE_FOLDER_PATTERN,
    ORIGIN_FOLDER_SUFFIX_PATTERN,
    FILE_NAME_PATTERN,
    SOURCE_FOLDER_PATTERN,
)
from domain.exceptions import (
    AlistamientoConfigError,
    FolderPathBuildError,
    FolderPathSuffixBuildError,
)
from domain.services.redshift_target_resolver import (
    build_redshift_arguments,
    get_assume_role_arn,
    load_target_registry,
    resolve_target_name,
)
from domain.services import alistamiento_config, emr_retry_policy, emr_target_resolver


logger = logging.getLogger(__name__)

_ENABLED_VALUES = {"1", "true", "si", "sí", "yes", "y"}


def _is_enabled(value) -> bool:
    """Interpreta el flag opcional del YAML. Ausente o false no activa el flujo."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in _ENABLED_VALUES
    return False


class StepFunctionDefinitionBuilder:
    """
    Class for building Step Function definitions from YAML configurations.
    """

    def __init__(
        self,
        step_function_name: str,
        yaml_config: dict,
        nit: str,
        file_info: FileInfo,
        notifier_lambda_arn: str,
        definition_key: str,
        definition_bucket: str,
        glue_job_name: str,
        cluster_manager_lambda_arn: str = "",
        alistamiento_glue_job_name: str = "",
        glue_job_name_xlsx: str = "",
    ):
        """
        Initializes the Step Function Definition Builder.

        Args:
            yaml_config (dict): The YAML config with the Step Function Definition.
            nit (str): NIT of the client.
            notifier_lambda_arn (str): ARN of the notifier Lambda function.
            definition_key (str): Key of the YAML file in S3.
            definition_bucket (str): Bucket S3 where the YAML file is located.
            glue_job_name (str): Name of the Glue job.
            alistamiento_glue_job_name (str): Name of the Glue job that builds the Excel
                (alistamiento). Only needed by products that declare `salidas.alistamiento`.
            glue_job_name_xlsx (str): Name of the Glue job that unifies the outputs in Excel
                mode (formato: xlsx). Used by `UnifyFilesGlueJob` instead of `glue_job_name`
                ONLY when the product declares `salidas.alistamiento`.
        """
        self.step_function_name = step_function_name
        self.yaml_config = yaml_config
        self.nit = nit
        self.file_info = file_info
        self.notifier_lambda_arn = notifier_lambda_arn
        self.definition_key = definition_key
        self.definition_bucket = definition_bucket
        self.glue_job_name = glue_job_name
        self.cluster_manager_lambda_arn = cluster_manager_lambda_arn
        self.alistamiento_glue_job_name = (alistamiento_glue_job_name or "").strip()
        self.glue_job_name_xlsx = (glue_job_name_xlsx or "").strip()

        # Inicializa atributos adicionales
        self.levels = yaml_config["procesos"]["niveles"]
        # `pipeline` a nivel de proceso (global). Opcional: si no está, el destino
        # por defecto es ALPHA. Se mantiene por retrocompatibilidad.
        self.pipeline = yaml_config["procesos"].get("pipeline")
        # Registro de destinos Redshift (Escenario C). Si REDSHIFT_TARGETS no está
        # configurado, se deriva de las variables clásicas (ALPHA/NEDA/HYBRID).
        self.redshift_targets = load_target_registry()
        # `emr_target` a nivel de proceso (global). Opcional: lo heredan los
        # procedimientos tipo 'emr' que no definan su propio destino.
        self.emr_target = yaml_config["procesos"].get("emr_target")
        # Registro de destinos EMR Serverless (opt-in). Vacío si EMR_TARGETS no está
        # configurado: en ese caso ningún procedimiento puede ser tipo 'emr'.
        self.emr_targets = emr_target_resolver.load_target_registry()
        # Paso EMR opcional entre SetVariables y el primer nivel (`procesos.emr_previo`).
        self.pre_emr = yaml_config["procesos"].get("emr_previo")
        self.output_path_prefix = yaml_config["procesos"]["directorio"]["ruta"]
        self.output_config = yaml_config["procesos"]["salidas"]
        self.enable_output_unification = self.output_config.get("aplica", False)
        # Alistamiento Excel (`salidas.alistamiento`). None si no aplica. Se valida aquí para
        # que un bloque mal formado falle en el build y no en la ejecución.
        self.alistamiento = alistamiento_config.resolve_alistamiento(self.output_config)
        # Modo descubrimiento (opt-in por YAML): las salidas tienen nombres independientes del
        # .val y su cantidad es dinamica, por lo que no se pueden precalcular en el build.
        self.enable_output_discovery = self.output_config.get("descubrir", False)
        self.level_names = [f"Nivel {level['nivel']}" for level in self.levels]
        self.states = {}
        # `gestionar_cluster` es opcional. Solo enciende/apaga clusters provisionados.
        self.manage_cluster = _is_enabled(
            yaml_config["procesos"].get("gestionar_cluster", False)
        )
        self.cluster_targets = (
            self._provisioned_clusters() if self.manage_cluster else []
        )
        if self.manage_cluster and self.cluster_targets and not self.cluster_manager_lambda_arn:
            raise ValueError(
                "gestionar_cluster está activo pero CLUSTER_MANAGER_LAMBDA_ARN no está configurado"
            )
        if self.manage_cluster and not self.cluster_targets:
            logger.warning(
                "gestionar_cluster activo sin clusters provisionados; se omite encendido y apagado"
            )

    def sp_parameters(self) -> dict:
        """
        Los 6 parámetros que el framework le pasa a cada Stored Procedure.

        Son los mismos valores, de las mismas fuentes, que usa `render_stored_procedure`
        para armar el `CALL`. Si cambia uno, hay que cambiar el otro: el alistamiento los
        recibe para identificar el mismo lote que procesaron los SP.
        """
        return {
            "execution_id": self.file_info.execution_id,
            "nit": self.nit,
            "folder_path": self.file_info.folder_path,
            "client_id": self.file_info.client_id,
            "billing_id": self.file_info.billing_id,
            "year_month": self.file_info.year_month,
        }

    def render_stored_procedure(self, step_procedure_name: str) -> str:
        """
        Renders a stored procedure call template with parameters.

        Args:
            step_procedure_name (str): The stored procedure call template.

        Returns:
            str: The stored procedure call with substituted parameters.
        """

        command = f"CALL {step_procedure_name}('{self.file_info.execution_id}', '{self.nit}','{self.file_info.folder_path}', '{self.file_info.client_id}', '{self.file_info.billing_id}', '{self.file_info.year_month}')"
        logger.info(f"Command: {command}")
        return command

    def build_set_variables_step(self, next_step: str) -> dict:
        """
        Builds set variables step
        """
        return {
            "Type": "Pass",
            "Next": next_step,
            "Assign": {
                "launcherTaskToken": "{% $states.input.launcherTaskToken %}",
                "mainBatchUUID": "{% $states.input.mainBatchUUID %}",
                "productId": self.file_info.product_id,
                "fileName": self.file_info.name_without_extension,
            },
        }

    def _build_folder_suffix(self, origin) -> str:
        """
        Build folder from origin

        Args:
            origin (str): final origin

        Return:
            folder_suffix (str): folder suffix
        """
        match = re.search(ORIGIN_FOLDER_SUFFIX_PATTERN, origin)
        if not match:
            raise FolderPathSuffixBuildError(origin)

        groups = re.findall(SOURCE_FOLDER_PATTERN, origin)
        return "".join(groups)

    def _build_folder_path(self, folder_suffix) -> str:
        """
        Build folder path from folder suffix

        Args:
            folder_suffix (str): folder suffix

        Return:
            folder_path (str): folder path
        """
        folder_path = (
            f"mergeTemp/{self.file_info.client_id}"
            f"{self.file_info.execution_id}-{self.file_info.billing_id}-"
            f"{self.file_info.year_month}_{folder_suffix}"
        )

        match = re.fullmatch(GLUE_FOLDER_PATTERN, folder_path)

        if not match:
            raise FolderPathBuildError(folder_path)

        return folder_path

    def _resolve_nombre_producto(self) -> str:
        """Mapea el lote al NOMBRE_PRODUCTO de Business Parameters / object-tracking."""
        if "pesvno" in self.file_info.folder_path.lower():
            return "PESVNO"
        return self.file_info.product_id

    def _build_discovery_config(self) -> list:
        """
        Builds the FOLDER_CONFIG for discovery mode.

        Instead of precomputing one folder per YAML entry, the Glue job receives a single
        scope prefix and lists its immediate subfolders at runtime. Each subfolder is named
        with the final output name, so output names stay fully independent of the .val while
        the scope prefix remains computable on both sides (SP and framework).

        Returns:
            list: Single-element FOLDER_CONFIG with a 'discover_prefix' key.
        """
        folders = self.output_config.get("carpetas", [])
        folder = folders[0] if folders else {}
        return [
            {
                "discover_prefix": f"mergeTemp/{self.file_info.name_without_extension}/",
                "headers": folder.get("cabeceras", False),
                "extension": folder.get("formato", "csv"),
            }
        ]

    def _glue_base_arguments(self) -> dict:
        """
        Builds the five arguments every output Glue job needs to locate a batch's outputs.

        Los usa el job de unificación y, cuando el producto pide alistamiento, también el
        job del Excel: ambos trabajan sobre las mismas carpetas de `salidas.carpetas`.

        Returns:
            dict: Glue arguments (keys with the `--` prefix).
        """
        if self.enable_output_discovery:
            unifiable_folders = self._build_discovery_config()
        else:
            unifiable_folders = []
            for folder in self.output_config.get("carpetas", []):
                folder_suffix: str = self._build_folder_suffix(folder.get("origen"))
                folder_path: str = self._build_folder_path(folder_suffix)
                unifiable_folders.append(
                    {
                        "folder_path": folder_path,
                        "headers": folder.get("cabeceras", False),
                        "extension": folder.get("formato", "csv"),
                    }
                )

        folders_json = json.dumps(unifiable_folders)

        return {
            "--OUTPUT_BASE_PREFIX": self.output_path_prefix,
            "--FOLDER_CONFIG": folders_json,
            # Trigger file key (e.g. PE0742/cliente...val) so Glue can publish .val/.inc
            # to the 'cargue de bases' bucket only when the batch succeeded.
            "--TRIGGER_KEY": self.file_info.key,
            "--NOMBRE_PRODUCTO": self._resolve_nombre_producto(),
            "--PAQUETE_ID": self.file_info.name_without_extension,
        }

    def _glue_task_state(
        self, step_name: str, job_name: str, glue_arguments: dict
    ) -> dict:
        """
        Builds a `glue:startJobRun.sync` Task for an output job.

        Misma forma para la unificación y el alistamiento, para que ambos registren su
        resultado y su error igual que cualquier otro paso del flujo.

        Args:
            step_name (str): Name of the state (also used as `failedStep` on error).
            job_name (str): Glue job to run.
            glue_arguments (dict): Job arguments (keys with the `--` prefix).

        Returns:
            dict: `{step_name: <Task state>}`, with `End: True` (the caller rewires it).
        """
        glue_step_name = step_name
        return {
            glue_step_name: {
                "Type": "Task",
                "Resource": "arn:aws:states:::glue:startJobRun.sync",
                "Arguments": {
                    "JobName": job_name,
                    "Arguments": glue_arguments,
                },
                "Output": {
                    "resourceTaskToken": "{% $states.context.Task.Token %}",
                },
                "Catch": [
                    {
                        "ErrorEquals": ["States.ALL"],
                        "Output": {
                            "error": "{% $states.errorOutput %}",
                            "failedStep": glue_step_name,
                        },
                        "Next": f"{glue_step_name}ExecutionRecord",
                    }
                ],
                "End": True,
            }
        }

    def build_glue_step(self) -> dict:
        """
        Builds the Glue Job step that unifies the outputs of the batch.

        Un producto SIN `salidas.alistamiento` usa el job de unificación compartido
        (`glue_job_name`), exactamente como antes. Un producto CON alistamiento usa el job de
        unificación en modo Excel (`glue_job_name_xlsx`), que deja los CSV en un prefijo
        intermedio para el job de alistamiento. El job compartido no tiene ese modo, así que no
        se admite el reemplazo silencioso: sin `glue_job_name_xlsx` el build falla.

        Returns:
            dict: Definition of the Glue Job step.

        Raises:
            AlistamientoConfigError: the product asks for alistamiento but there is no
                Excel-mode unification job configured.
        """
        job_name = self.glue_job_name
        if self.alistamiento is not None:
            self._require_xlsx_unification_job()
            job_name = self.glue_job_name_xlsx
        return self._glue_task_state(
            "UnifyFilesGlueJob", job_name, self._glue_base_arguments()
        )

    def build_alistamiento_step(self) -> dict:
        """
        Builds the Glue Job step that builds the Excel (alistamiento) from the unified outputs.

        Es un job APARTE del de unificación: el Excel junta N salidas en un solo entregable
        y necesita memoria y dependencias (openpyxl) que el job compartido por todos los
        productos no debe cargar. Corre después de la unificación y solo si el producto
        declara `salidas.alistamiento`.

        Recibe los cinco argumentos de la unificación (para ubicar las salidas), la
        plantilla y los seis datos del lote que reciben los Stored Procedures.

        Returns:
            dict: Definition of the alistamiento Glue Job step.

        Raises:
            AlistamientoConfigError: the product asks for alistamiento but there is no
                alistamiento job configured.
        """
        if self.alistamiento is None:
            raise AlistamientoConfigError(
                "build_alistamiento_step() requiere 'salidas.alistamiento' activo."
            )
        self._require_alistamiento_job()
        glue_arguments = self._glue_base_arguments()
        glue_arguments.update(
            self.alistamiento.glue_arguments(
                self.definition_bucket, self.sp_parameters()
            )
        )
        return self._glue_task_state(
            self.ALISTAMIENTO_STEP_NAME, self.alistamiento_glue_job_name, glue_arguments
        )

    def _require_alistamiento_job(self) -> None:
        """Falla si hay alistamiento pero el Builder no sabe qué job de Glue lo ejecuta."""
        if not self.alistamiento_glue_job_name:
            raise AlistamientoConfigError(
                "'salidas.alistamiento' está activo pero el Builder no tiene el nombre del "
                "job de Glue del alistamiento (variable de entorno "
                "ALISTAMIENTO_GLUE_JOB_NAME). Se falla aquí en vez de omitir el Excel en "
                "silencio."
            )

    def _require_xlsx_unification_job(self) -> None:
        """Falla si hay alistamiento pero el Builder no sabe qué job unifica en modo Excel."""
        if not self.glue_job_name_xlsx:
            raise AlistamientoConfigError(
                "'salidas.alistamiento' está activo pero el Builder no tiene el nombre del "
                "job de Glue que unifica en modo Excel (variable de entorno "
                "GLUE_JOB_NAME_XLSX). Se falla aquí en vez de usar el job de unificación "
                "compartido, que no deja los CSV para el alistamiento."
            )

    def _add_glue_job_states(
        self,
        states: dict,
        glue_step: dict,
        step_name: str,
        success_next: str | None = None,
    ) -> None:
        """
        Adds a Glue Task with its execution record and error check to `states`.

        Args:
            states (dict): State machine states being built (modified in place).
            glue_step (dict): `{step_name: <Task>}` from `_glue_task_state`.
            step_name (str): Name of the Task state.
            success_next (str | None): State after a successful run. By default, the end of
                the flow (`_success_next`).
        """
        states[step_name] = glue_step[step_name]

        # Remove End: True and add transition to execution record
        states[step_name].pop("End", None)
        states[step_name]["Next"] = f"{step_name}ExecutionRecord"

        # Add execution record state for Glue job
        record = self.build_execution_record_state(step_name, is_glue=True)
        states[f"{step_name}ExecutionRecord"] = record[f"{step_name}ExecutionRecord"]

        # Add error check state for Glue job
        error_check = self.build_glue_error_check_state(step_name, success_next)
        states[f"{step_name}ErrorCheck"] = error_check[f"{step_name}ErrorCheck"]

    def build_redshift_state(
        self, step_name: str, stored_procedure_call: str, step_pipeline=None
    ) -> dict:
        """
        Builds a state to execute Redshift.

        Soporta un número arbitrario de destinos (Escenario C) resueltos mediante el
        registro de targets. El destino se determina por prioridad:
        `step_pipeline` (por-step) > `self.pipeline` (por-proceso) > ALPHA (default).

        Retrocompatibilidad: si no se define `pipeline` en ningún nivel, el destino es
        ALPHA (cluster aprovisionado), exactamente igual que el comportamiento previo.

        Args:
            step_name (str): Name of the step.
            stored_procedure_call (str): Call to the stored procedure.
            step_pipeline (str | None): Destino Redshift específico del procedimiento.

        Returns:
            dict: Definition of the Redshift state.
        """
        target_name = resolve_target_name(step_pipeline, self.pipeline)
        arguments = build_redshift_arguments(
            self.redshift_targets, target_name, stored_procedure_call
        )
        assume_role_arn = get_assume_role_arn(self.redshift_targets, target_name)
        logger.info(
            "Step '%s' enrutado al destino Redshift '%s'", step_name, target_name
        )

        state = {
            "Type": "Task",
            "Resource": "arn:aws:states:::aws-sdk:redshiftdata:executeStatement",
            "Arguments": arguments,
            "Output": {
                "statementId": "{% $states.result.Id %}",
            },
            "Catch": [
                {
                    "ErrorEquals": ["States.ALL"],
                    "Output": {
                        "error": "{% $states.errorOutput %}",
                        "failedStep": step_name,
                    },
                    "Next": f"{step_name}ExecutionRecord",
                }
            ],
            "Next": f"{step_name}StoredProcedureRecord",
        }

        # Cross-account: `Credentials` es un campo del state, hermano de `Resource`
        # y `Arguments` (ASL no lo admite anidado dentro de `Arguments`).
        if assume_role_arn:
            state["Credentials"] = {"RoleArn": assume_role_arn}

        return {step_name: state}

    def build_emr_state(
        self,
        step_name: str,
        proc: dict,
        policy: "emr_retry_policy.EmrRetryPolicy | None" = None,
        attempt_var: str = emr_retry_policy.ATTEMPT_VAR,
    ) -> dict:
        """
        Builds a state to run an EMR Serverless job (synchronous).

        Genera un estado `emr-serverless:startJobRun.sync`: Step Functions arranca el job
        y espera (síncrono) a que finalice, igual patrón que el estado Glue. La aplicación
        EMR y su execution role ya existen; se referencian por ARN/ID desde EMR_TARGETS.

        El destino se resuelve por prioridad: `emr_target` por-procedimiento >
        `emr_target` por-proceso > destino por defecto del registro.

        Args:
            step_name (str): Name of the step.
            proc (dict): Procedure configuration from YAML (campos EMR opcionales).
            policy (EmrRetryPolicy | None): política de reintentos/timeout ya resuelta;
                si es None se resuelve desde `proc` (`reintentos`, `timeout_segundos`).
            attempt_var (str): nombre de la variable de estado con los intentos fallidos.

        Returns:
            dict: Definition of the EMR Serverless state.
        """
        step_emr_target = proc.get("emr_target")
        target_name = emr_target_resolver.resolve_target_name(
            step_emr_target, self.emr_target
        )

        # Nombre legible de la ejecución: <producto>-<paquete>-<step> (sin espacios).
        execution_name = re.sub(
            r"[^A-Za-z0-9._-]", "_",
            f"{self.file_info.product_id}-{self.file_info.name_without_extension}-{step_name}",
        )[:63]

        arguments = emr_target_resolver.build_emr_arguments(
            registry=self.emr_targets,
            target_name=target_name,
            entry_point=proc.get("entry_point"),
            entry_point_arguments=emr_target_resolver.render_entry_point_arguments(
                proc.get("entry_point_arguments"), self._emr_placeholder_context()
            ),
            spark_submit_parameters=proc.get("spark_submit_parameters"),
            execution_name=execution_name,
        )
        logger.info(
            "Step '%s' enrutado al destino EMR Serverless '%s'", step_name, target_name
        )

        policy = policy or emr_retry_policy.resolve_retry_policy(proc)

        catch = {
            "ErrorEquals": ["States.ALL"],
            "Output": {
                "error": "{% $states.errorOutput %}",
                "failedStep": step_name,
            },
            "Next": f"{step_name}ExecutionRecord",
        }
        if policy.retries_enabled:
            # Cuenta intentos fallidos en una variable local de la rama (la inicializa
            # `<step>RetryInit`); el ErrorCheck decide si reintenta con ese contador.
            catch["Assign"] = {attempt_var: f"{{% ${attempt_var} + 1 %}}"}

        state = {
            "Type": "Task",
            "Resource": "arn:aws:states:::emr-serverless:startJobRun.sync",
            "Arguments": arguments,
            "Output": {
                "jobRunId": "{% $states.result.JobRunId %}",
            },
            "Catch": [catch],
            "Next": f"{step_name}ExecutionRecord",
        }
        # Tope de duración por intento; al vencer, Step Functions cancela el job run y
        # el error (States.Timeout) entra al mismo flujo de Catch/reintento.
        if policy.timeout_seconds is not None:
            state["TimeoutSeconds"] = policy.timeout_seconds

        # Cross-account: `Credentials` es un campo del Task state (no de Arguments).
        credentials = emr_target_resolver.build_task_credentials(
            self.emr_targets, target_name
        )
        if credentials:
            state["Credentials"] = credentials

        return {step_name: state}

    def build_emr_execution_record_state(
        self,
        step_name: str,
        policy: "emr_retry_policy.EmrRetryPolicy | None" = None,
        attempt_var: str = emr_retry_policy.ATTEMPT_VAR,
    ) -> dict:
        """
        Builds an execution logging state in DynamoDB for an EMR step (JSONata).

        Espejo de build_execution_record_state, pero para recursos EMR Serverless:
        registra en DynamoDB el resultado del job (éxito o error) y transiciona al
        ErrorCheck del step.

        Con reintentos habilitados, cada intento (fallido o exitoso) genera su propio
        registro (el SK incluye `$now()`) con los atributos `attempt` y `maxAttempts`.

        Args:
            step_name (str): Name of the step.
            policy (EmrRetryPolicy | None): política del paso; None = sin atributos de intento.

        Returns:
            dict: Definition of the EMR execution record state.
        """
        next_state = f"{step_name}ErrorCheck"
        resource_name = "EMRServerless"
        # `error` es un objeto {Error, Cause}; un atributo "S" de DynamoDB exige texto.
        log_message = (
            "{% $exists($states.input.error) ? $string($states.input.error) "
            ": 'Ejecutado correctamente' %}"
        )

        dynamo_item = {
            "PK": {"S": "{% $productId %}"},
            "SK": {"S": "{% $mainBatchUUID & '#" + resource_name + "#' & $now() %}"},
            "createdDate": {"S": "{% $substring($now(), 0, 10) %}"},
            "timeStampEvent": {"S": "{% $now() %}"},
            "executionUUID": {"S": "{% $mainBatchUUID %}"},
            "logMessage": {"S": log_message},
            "taskToken": {"S": ""},
            "bizagiID": {"S": self.file_info.execution_id},
            "BizagiID#TimeStamp": {
                "S": f"{{% '{self.file_info.execution_id}' & '#' & $now() %}}"
            },
            "clientID": {"S": self.file_info.client_id[:-3]},
            "stateMachineExecutionArn": {"S": "{% $states.context.Execution.Id %}"},
            "resourceName": {"S": resource_name},
            "jobRunId": {
                "S": "{% $exists($states.input.jobRunId) ? $states.input.jobRunId : '' %}"
            },
        }

        if policy is not None and policy.retries_enabled:
            # `$<attempt_var>` = intentos fallidos acumulados. Si este registro es de un
            # fallo, ese valor ya incluye el intento que acaba de fallar; si es de un
            # éxito, el intento exitoso es el siguiente.
            dynamo_item["attempt"] = {
                "S": (
                    f"{{% $string($exists($states.input.error) ? ${attempt_var} "
                    f": ${attempt_var} + 1) %}}"
                )
            }
            dynamo_item["maxAttempts"] = {"S": str(policy.max_attempts)}

        return {
            f"{step_name}ExecutionRecord": {
                "Type": "Task",
                "Resource": "arn:aws:states:::aws-sdk:dynamodb:putItem",
                "Arguments": {
                    "TableName": settings.main_batch_event_table,
                    "Item": dynamo_item,
                },
                "Output": "{% $states.input %}",
                "Catch": [
                    {
                        "ErrorEquals": ["States.ALL"],
                        "Output": {
                            "error": "{% $states.errorOutput %}",
                            "failedStep": f"{step_name}ExecutionRecord",
                        },
                        "Next": next_state,
                    }
                ],
                "Next": next_state,
            }
        }

    def build_describe_statement_state(
        self, step_name: str, assume_role_arn: str | None = None
    ) -> dict:
        """
        Builds a state to describe a Redshift statement to get error details.
        This step runs between StoredProcedureRecord and ExecutionRecord when there is an error.

        Args:
            step_name (str): Name of the step.
            assume_role_arn (str | None): Rol cross-account a asumir (mismo destino
                Redshift del executeStatement), o None si es same-account.

        Returns:
            dict: Definition of the describe statement state.
        """
        state = {
            "Type": "Task",
            "Resource": "arn:aws:states:::aws-sdk:redshiftdata:describeStatement",
            "Arguments": {"Id": "{% $states.input.statementId %}"},
            "Output": {
                "statementId": "{% $states.input.statementId %}",
                "error": "{% $states.result.Error ? { 'Error': $exists($states.input.error.Error) ? $states.input.error.Error : $states.result.Error, 'Cause': $states.result.Error } : ($exists($states.input.error) ? $states.input.error : null) %}",
                "errorMessage": "{% $states.result.Error ? $states.result.Error : null %}",
                "queryStatus": "{% $states.result.Status %}",
                "resourceTaskToken": "{% $states.input.resourceTaskToken %}",
                "failedStep": "{% $states.input.failedStep ? $states.input.failedStep : null %}",
            },
            "Catch": [
                {
                    "ErrorEquals": ["States.ALL"],
                    "Output": {
                        "error": "{% $states.errorOutput %}",
                        "statementId": "{% $states.input.statementId %}",
                        "resourceTaskToken": "{% $states.input.resourceTaskToken %}",
                        "failedStep": f"{step_name}DescribeStatement",
                    },
                    "Next": f"{step_name}ExecutionRecord",
                }
            ],
            "Next": f"{step_name}ExecutionRecord",
        }

        # Cross-account: mismo rol que el executeStatement, ya que el statementId
        # a describir vive en la cuenta destino.
        if assume_role_arn:
            state["Credentials"] = {"RoleArn": assume_role_arn}

        return {f"{step_name}DescribeStatement": state}

    def build_stored_procedure_record(self, step_name: str, sql: str) -> dict:
        """
        Builds a stored procedure logging state in DynamoDB using JSONata.
        """
        return {
            f"{step_name}StoredProcedureRecord": {
                "Type": "Task",
                "Resource": "arn:aws:states:::aws-sdk:dynamodb:putItem.waitForTaskToken",
                "Arguments": {
                    "TableName": settings.main_batch_event_table,
                    "Item": {
                        "PK": {"S": "StatementId"},
                        "SK": {"S": "{% $states.input.statementId %}"},
                        "executionUUID": {"S": "{% $mainBatchUUID %}"},
                        "fullPath": {"S": self.file_info.key},
                        "sql": {"S": sql},
                        "taskToken": {"S": "{% $states.context.Task.Token %}"},
                        "createdDate": {"S": "{% $substring($now(), 0, 10) %}"},
                    },
                },
                "Output": {
                    "statementId": "{% $states.input.statementId %}",
                    "resourceTaskToken": "{% $states.context.Task.Token %}",
                    "failedStep": "{% $states.input.failedStep ? $states.input.failedStep : null %}",
                },
                "Catch": [
                    {
                        "ErrorEquals": ["States.ALL"],
                        "Output": {
                            "error": "{% $states.errorOutput %}",
                            "statementId": "{% $states.input.statementId %}",
                            "resourceTaskToken": "{% $states.context.Task.Token %}",
                            "failedStep": f"{step_name}StoredProcedureRecord",
                        },
                        "Next": f"{step_name}DescribeStatement",
                    }
                ],
                "Next": f"{step_name}ExecutionRecord",
            }
        }

    def build_execution_record_state(self, step_name: str, is_glue=False) -> dict:
        """
        Builds an execution logging state in DynamoDB using JSONata.

        Args:
            step_name (str): Name of the step.
            is_glue (bool): Indicates if it is a record for a Glue or Redshift step.

        Returns:
            dict: Definition of the execution record state.
        """
        next_state = f"{step_name}ErrorCheck"
        # Para Glue el recurso se llama como el paso (UnifyFilesGlueJob, AlistamientoGlueJob).
        resource_name = step_name if is_glue else "RedshiftData"

        if is_glue:
            log_message = "{% $exists($states.input.error) ? $states.input.error : 'Ejecutado correctamente' %}"
        else:
            log_message = (
                "{% $exists($states.input.errorMessage) ? $states.input.errorMessage : "
                + "($exists($states.input.error) ? $states.input.error : 'Ejecutado correctamente') %}"
            )

        dynamo_item = {
            "PK": {"S": "{% $productId %}"},
            "SK": {"S": "{% $mainBatchUUID & '#" + resource_name + "#' & $now() %}"},
            "createdDate": {"S": "{% $substring($now(), 0, 10) %}"},
            "timeStampEvent": {"S": "{% $now() %}"},
            "executionUUID": {"S": "{% $mainBatchUUID %}"},
            "logMessage": {"S": log_message},
            "taskToken": {
                "S": "{% $exists($states.input.resourceTaskToken) ? $states.input.resourceTaskToken : '' %}"
            },
            "bizagiID": {"S": self.file_info.execution_id},
            "BizagiID#TimeStamp": {
                "S": f"{{% '{self.file_info.execution_id}' & '#' & $now() %}}"
            },
            "clientID": {"S": self.file_info.client_id[:-3]},
            "stateMachineExecutionArn": {"S": "{% $states.context.Execution.Id %}"},
            "resourceName": {"S": resource_name},
        }

        if not is_glue:
            dynamo_item["StoredProcedure"] = {"S": "{% $states.input.statementId %}"}

        return {
            f"{step_name}ExecutionRecord": {
                "Type": "Task",
                "Resource": "arn:aws:states:::aws-sdk:dynamodb:putItem",
                "Arguments": {
                    "TableName": settings.main_batch_event_table,
                    "Item": dynamo_item,
                },
                "Output": "{% $states.input %}",
                "Catch": [
                    {
                        "ErrorEquals": ["States.ALL"],
                        "Output": {
                            "error": "{% $states.errorOutput %}",
                            "failedStep": f"{step_name}ExecutionRecord",
                        },
                        "Next": next_state,
                    }
                ],
                "Next": next_state,
            }
        }

    def build_error_check_state(self, step_name: str) -> dict:
        """
        Build an error check state.

        Args:
            step_name (str): Name of the step.

        Returns:
            dict: Definition of the error check state.
        """
        return {
            f"{step_name}ErrorCheck": {
                "Type": "Choice",
                "Choices": [
                    {
                        "Condition": "{% $exists($states.input.error) %}",
                        "Next": f"{step_name}FailState",
                    }
                ],
                "Default": f"{step_name}End",
            },
            f"{step_name}FailState": {
                "Type": "Fail",
                "Error": f"{{% '{self.step_function_name}' & '|' & $states.input.failedStep & '|' & $states.input.error.Error  %}}",
                "Cause": "{% $states.input.error.Cause %}",
            },
            f"{step_name}End": {"Type": "Pass", "End": True},
        }

    def build_glue_error_check_state(
        self, step_name: str, success_next: str | None = None
    ) -> dict:
        """
        Build an error check state.

        Args:
            step_name (str): Name of the step.
            success_next (str | None): State to go to when the step succeeded. By default,
                the end of the flow (`_success_next`).

        Returns:
            dict: Definition of the error check state for Glue.
        """
        return {
            f"{step_name}ErrorCheck": {
                "Type": "Choice",
                "Choices": [
                    {
                        "Condition": "{% $exists($states.input.error) %}",
                        "Output": {
                            "Error": f"{{% '{self.step_function_name}' & '|' & $states.input.failedStep & '|' & $states.input.error.Error  %}}",
                            "Cause": "{% $states.input.error.Cause %}",
                        },
                        "Next": self._failure_next(),
                    }
                ],
                "Default": success_next or self._success_next(),
            },
        }

    def build_notify_success_state(self) -> dict:
        """
        Build the state to notify success.

        Returns:
            dict: Definition of the success notification state.
        """
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::lambda:invoke.waitForTaskToken",
            "Arguments": {
                "FunctionName": self.notifier_lambda_arn,
                "Payload": {
                    "taskToken": "{% $states.context.Task.Token %}",
                    "launcherTaskToken": "{% $launcherTaskToken %}",
                    "status": "success",
                    "mainBatchUUID": "{% $mainBatchUUID %}",
                    "fullPath": self.file_info.key,
                },
            },
            "End": True,
        }

    def build_notify_failure_state(self) -> dict:
        """
        Build the state to notify failure.

        Returns:
            dict: Definition of the failure notification state.
        """
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::lambda:invoke.waitForTaskToken",
            "Arguments": {
                "FunctionName": self.notifier_lambda_arn,
                "Payload": {
                    "taskToken": "{% $states.context.Task.Token %}",
                    "launcherTaskToken": "{% $launcherTaskToken %}",
                    "status": "failure",
                    "error": "{% $exists($states.input.error) ? "
                    + "$states.input.error : "
                    + "$states.input %}",
                    "mainBatchUUID": "{% $mainBatchUUID %}",
                    "fullPath": self.file_info.key,
                },
            },
            "End": True,
        }

    def _success_next(self) -> str:
        """Estado siguiente cuando el proceso termina bien."""
        if self.cluster_targets:
            return "PauseRedshiftClusterRequest"
        return "NotifySuccess"

    def _failure_next(self) -> str:
        """Estado siguiente cuando el proceso falla. Apaga el cluster si se encendió."""
        if self.cluster_targets:
            return "PauseRedshiftClusterOnFailure"
        return "NotifyFailure"

    def _provisioned_clusters(self) -> list:
        """Clusters provisionados usados por el proceso. Serverless no se enciende ni se apaga."""
        target_names = set()
        for level in self.levels:
            for proc in level.get("procedimientos", []):
                target_names.add(resolve_target_name(proc.get("pipeline"), self.pipeline))

        clusters = []
        seen = set()
        for target_name in sorted(target_names):
            target = self.redshift_targets.get(target_name)
            if target is None:
                continue
            if str(target.get("type", "")).lower() != "provisioned":
                continue
            cluster_id = str(target.get("cluster_id") or "").strip()
            if not cluster_id or cluster_id in seen:
                continue
            seen.add(cluster_id)
            entry = {"clusterIdentifier": cluster_id}
            assume_role_arn = str(target.get("assume_role_arn") or "").strip()
            if assume_role_arn:
                entry["assumeRoleArn"] = assume_role_arn
            clusters.append(entry)
        return clusters

    def add_cluster_power_states(
        self,
        states: dict,
        action: str,
        entry_name: str,
        next_state: str,
        on_error: str,
        restore_failure: bool = False,
    ) -> None:
        """Encadena petición, choice y espera por evento para cada cluster provisionado."""
        final_next = next_state
        if restore_failure:
            states[f"{entry_name}Restore"] = {
                "Type": "Pass",
                "Output": "{% $batchFailure %}",
                "Next": next_state,
            }
            final_next = f"{entry_name}Restore"
            states[entry_name] = {
                "Type": "Pass",
                "Assign": {"batchFailure": "{% $states.input %}"},
                "Next": self._cluster_request_name(entry_name, 0),
            }

        error_next = final_next if restore_failure else on_error
        following = final_next
        for index in reversed(range(len(self.cluster_targets))):
            cluster = self.cluster_targets[index]
            request_name = self._cluster_request_name(entry_name, index)
            choice_name = f"{request_name}Choice"
            wait_name = f"{request_name}Wait"
            states[request_name] = self._cluster_request_state(
                action, cluster, choice_name, error_next
            )
            states[choice_name] = {
                "Type": "Choice",
                "Choices": [
                    {
                        "Condition": "{% $states.input.pending %}",
                        "Next": wait_name,
                    }
                ],
                "Default": following,
            }
            states[wait_name] = self._cluster_wait_state(
                action, cluster, following, error_next, restore_failure
            )
            following = request_name

    def _cluster_request_name(self, entry_name: str, index: int) -> str:
        if index == 0:
            return entry_name if entry_name.endswith("Request") else f"{entry_name}Request"
        return f"{entry_name}Cluster{index}Request"

    def _cluster_request_state(self, action: str, cluster: dict, next_state: str, on_error: str) -> dict:
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::lambda:invoke",
            "Arguments": {
                "FunctionName": self.cluster_manager_lambda_arn,
                "Payload": {
                    "action": action,
                    "clusterIdentifier": cluster["clusterIdentifier"],
                    "assumeRoleArn": cluster.get("assumeRoleArn", ""),
                },
            },
            "Output": "{% $states.result.Payload %}",
            "TimeoutSeconds": 120,
            "Catch": [{"ErrorEquals": ["States.ALL"], "Next": on_error}],
            "Next": next_state,
        }

    def _cluster_wait_state(
        self,
        action: str,
        cluster: dict,
        next_state: str,
        on_error: str,
        restore_failure: bool,
    ) -> dict:
        """Estado que guarda el task token y espera el evento de EventBridge."""
        cluster_id = cluster["clusterIdentifier"]
        output = "{% $batchFailure %}" if restore_failure else "{% $states.input %}"
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::aws-sdk:dynamodb:putItem.waitForTaskToken",
            "Arguments": {
                "TableName": settings.main_batch_event_table,
                "Item": {
                    "PK": {"S": "ClusterPower"},
                    "SK": {
                        "S": "{% '"
                        + cluster_id
                        + "#"
                        + action
                        + "#' & $mainBatchUUID %}"
                    },
                    "clusterIdentifier": {"S": cluster_id},
                    "action": {"S": action},
                    "assumeRoleArn": {"S": cluster.get("assumeRoleArn", "")},
                    "taskToken": {"S": "{% $states.context.Task.Token %}"},
                    "executionUUID": {"S": "{% $mainBatchUUID %}"},
                    "createdDate": {"S": "{% $substring($now(), 0, 10) %}"},
                },
            },
            "Output": output,
            "Catch": [{"ErrorEquals": ["States.ALL"], "Next": on_error}],
            "Next": next_state,
        }

    def build_level_branches(self, level: dict) -> list:
        """
        Build the branches for a level.

        Args:
            level (dict): Level configuration from YAML.

        Returns:
            list: List of branches for the level.
        """
        branches = []
        for proc in level.get("procedimientos", []):
            step_name = proc["step_name"]
            # EMR Serverless (opt-in): un procedimiento con `tipo: emr` genera una rama EMR
            # y no pasa por la l?gica Redshift de abajo (que queda sin cambios).
            if str(proc.get("tipo") or "redshift").strip().lower() == "emr":
                branches.append(self._build_emr_branch(step_name, proc))
                continue
            step_procedure = proc["step_procedure"]
            # `pipeline` opcional por-procedimiento (Escenario C). Si no está, se hereda
            # el pipeline del proceso o, en su defecto, ALPHA.
            step_pipeline = proc.get("pipeline")

            stored_procedure_call = self.render_stored_procedure(step_procedure)

            redshift_state = self.build_redshift_state(
                step_name, stored_procedure_call, step_pipeline=step_pipeline
            )
            stored_procedure_record_state = self.build_stored_procedure_record(
                step_name, stored_procedure_call
            )
            target_name = resolve_target_name(step_pipeline, self.pipeline)
            assume_role_arn = get_assume_role_arn(self.redshift_targets, target_name)
            describe_statement_state = self.build_describe_statement_state(
                step_name, assume_role_arn=assume_role_arn
            )
            execution_record_state = self.build_execution_record_state(
                step_name, is_glue=False
            )
            error_check_state = self.build_error_check_state(step_name)

            branch = {
                "StartAt": step_name,
                "States": {
                    **redshift_state,
                    **{
                        f"{step_name}StoredProcedureRecord": stored_procedure_record_state[
                            f"{step_name}StoredProcedureRecord"
                        ]
                    },
                    **{
                        f"{step_name}DescribeStatement": describe_statement_state[
                            f"{step_name}DescribeStatement"
                        ]
                    },
                    **{
                        f"{step_name}ExecutionRecord": execution_record_state[
                            f"{step_name}ExecutionRecord"
                        ]
                    },
                    **error_check_state,
                },
            }
            branches.append(branch)

        return branches

    def _build_emr_branch(self, step_name: str, proc: dict) -> dict:
        """
        Build a parallel branch that runs an EMR Serverless job (síncrono).

        Reutiliza el mismo esquema de ExecutionRecord + ErrorCheck que la rama Redshift,
        para que el logging en DynamoDB y la propagación de errores sean consistentes.
        """
        policy = emr_retry_policy.resolve_retry_policy(proc)
        emr_state = self.build_emr_state(step_name, proc, policy)
        execution_record_state = self.build_emr_execution_record_state(
            step_name, policy
        )
        error_check_state = self.build_error_check_state(step_name)

        states = {
            **emr_state,
            **{
                f"{step_name}ExecutionRecord": execution_record_state[
                    f"{step_name}ExecutionRecord"
                ]
            },
            **error_check_state,
        }
        start_at = self._add_emr_retry_loop(states, step_name, policy)

        return {"StartAt": start_at, "States": states}

    def _add_emr_retry_loop(
        self,
        states: dict,
        step_name: str,
        policy: "emr_retry_policy.EmrRetryPolicy",
        attempt_var: str = emr_retry_policy.ATTEMPT_VAR,
    ) -> str:
        """
        Agrega a `states` el bucle de reintentos de un paso EMR y devuelve el estado de entrada.

        Bucle: ErrorCheck -> WaitRetry -> mismo Task. `<step>RetryInit` deja el contador de
        intentos fallidos en 0 y es el punto de entrada. El reintento se evalúa antes que el
        chequeo de error final (se inserta como primera opción del Choice `<step>ErrorCheck`,
        que debe existir en `states`). Sin reintentos no agrega nada y la entrada es el Task.

        Returns:
            str: nombre del estado por el que se entra al paso.
        """
        if not policy.retries_enabled:
            return step_name

        retry_init = f"{step_name}RetryInit"
        wait_retry = f"{step_name}WaitRetry"
        states[retry_init] = {
            "Type": "Pass",
            "Assign": {attempt_var: 0},
            "Next": step_name,
        }
        states[wait_retry] = {
            "Type": "Wait",
            "Seconds": emr_retry_policy.build_wait_seconds_expression(
                policy, attempt_var
            ),
            "Next": step_name,
        }
        states[f"{step_name}ErrorCheck"]["Choices"].insert(
            0,
            {
                "Condition": emr_retry_policy.build_retry_condition(
                    step_name, policy, attempt_var
                ),
                "Next": wait_retry,
            },
        )
        return retry_init

    def _emr_placeholder_context(self) -> dict:
        """Datos de la corrida disponibles como `{placeholder}` en `entry_point_arguments`."""
        info = self.file_info
        return {
            "file_key": info.key,
            "file_name": info.name,
            "package_id": info.name_without_extension,
            "execution_id": info.execution_id,
            "client_id": info.client_id,
            "product_id": info.product_id,
            "billing_id": info.billing_id,
            "year_month": info.year_month,
            "folder_path": info.folder_path,
            "nit": self.nit,
            "output_prefix": self.output_path_prefix,
        }

    # Estado que ejecuta el job de Glue del Excel (solo existe si el producto lo pide).
    ALISTAMIENTO_STEP_NAME = "AlistamientoGlueJob"

    # Estados de primer nivel que el paso previo no puede pisar.
    _RESERVED_STATE_NAMES = frozenset(
        {
            "SetVariables",
            "NotifyFailure",
            "NotifySuccess",
            "UnifyFilesGlueJob",
            "AlistamientoGlueJob",
        }
    )

    def build_pre_emr_states(self, next_state: str) -> tuple[str, dict]:
        """
        Builds the optional EMR step that runs between SetVariables and the first level.

        Se declara en `procesos.emr_previo` (mismos campos que un procedimiento `tipo: emr`).
        A diferencia de los pasos EMR dentro de un nivel, este Task vive en el nivel superior
        de la máquina (no dentro de un Parallel), por lo que no hay un Catch externo que lo
        lleve a NotifyFailure: el ErrorCheck enruta él mismo al estado de fallo (NotifyFailure, o el apagado del\n        cluster si se gestiona; patrón del Glue)
        para que el launcher reciba el fallo en vez de quedar esperando su task token.

        Estados: [<step>RetryInit] -> <step> -> <step>ExecutionRecord -> <step>ErrorCheck ->
        (<step>WaitRetry -> <step>) | NotifyFailure | <next_state>.

        Args:
            next_state (str): estado al que se pasa si el paso termina bien (Nivel 1).

        Returns:
            tuple[str, dict]: (estado de entrada del paso, estados a agregar a la máquina).
        """
        pre = self.pre_emr
        step_name = str(pre.get("step_name") or "PasoEmrPrevio").strip()

        # Step Functions limita los nombres de estado a 80 caracteres y este paso agrega
        # sufijos como `ExecutionRecord` (15).
        if not 0 < len(step_name) <= 60:
            raise emr_target_resolver.EMRTargetError(
                "emr_previo.step_name debe tener entre 1 y 60 caracteres."
            )
        taken = (
            set(self._RESERVED_STATE_NAMES)
            | set(self.level_names)
            | {p.get("step_name") for lvl in self.levels for p in lvl.get("procedimientos", [])}
        )
        if step_name in taken:
            raise emr_target_resolver.EMRTargetError(
                f"emr_previo.step_name '{step_name}' ya lo usa otro estado de la máquina."
            )
        if str(pre.get("tipo") or "emr").strip().lower() != "emr":
            raise emr_target_resolver.EMRTargetError(
                "emr_previo solo admite 'tipo: emr' (o sin 'tipo')."
            )

        attempt_var = emr_retry_policy.PRE_ATTEMPT_VAR
        policy = emr_retry_policy.resolve_retry_policy(pre)

        emr_state = self.build_emr_state(step_name, pre, policy, attempt_var)
        record = self.build_emr_execution_record_state(step_name, policy, attempt_var)
        error_check = f"{step_name}ErrorCheck"

        states = {
            **emr_state,
            f"{step_name}ExecutionRecord": record[f"{step_name}ExecutionRecord"],
            error_check: {
                "Type": "Choice",
                "Choices": [
                    {
                        "Condition": "{% $exists($states.input.error) %}",
                        "Output": {
                            "Error": f"{{% '{self.step_function_name}' & '|' & $states.input.failedStep & '|' & $states.input.error.Error %}}",
                            "Cause": "{% $states.input.error.Cause %}",
                        },
                        "Next": self._failure_next(),
                    }
                ],
                "Default": next_state,
            },
        }
        entry = self._add_emr_retry_loop(states, step_name, policy, attempt_var)
        return entry, states

    def build_level_state(self, idx: int, level: dict) -> dict:
        """
        Build the state for a level.

        Args:
            idx (int): Level index.
            level (dict): Level configuration from YAML.

        Returns:
            dict: Definition of the level state.
        """
        branches = self.build_level_branches(level)

        state = {
            "Type": "Parallel",
            "Branches": branches,
            "Catch": [
                {
                    "ErrorEquals": ["States.ALL"],
                    "Next": self._failure_next(),
                }
            ],
        }

        if idx == len(self.levels) - 1:
            if (
                self.enable_output_unification
                and len(self.output_config.get("carpetas", [])) > 0
            ):
                state["Next"] = "UnifyFilesGlueJob"
            else:
                state["Next"] = self._success_next()
        else:
            state["Next"] = self.level_names[idx + 1]

        return state

    def build(self) -> dict:
        """
        Build dynamic step function.

        Returns:
            dict: Complete definition of the Step Function.
        """
        states = {}

        first_state = self.level_names[0]
        pre_states = {}
        if self.pre_emr is not None:
            if not isinstance(self.pre_emr, dict):
                raise emr_target_resolver.EMRTargetError(
                    "'emr_previo' debe ser un objeto (mapa)."
                )
            first_state, pre_states = self.build_pre_emr_states(first_state)

        # Orden: SetVariables -> encender cluster (si aplica) -> EMR previo (si aplica)
        # -> primer nivel.
        if self.cluster_targets:
            states["SetVariables"] = self.build_set_variables_step("ResumeRedshiftClusterRequest")
            self.add_cluster_power_states(
                states,
                action="resume",
                entry_name="ResumeRedshiftCluster",
                next_state=first_state,
                on_error="NotifyFailure",
            )
        else:
            states["SetVariables"] = self.build_set_variables_step(first_state)
        states.update(pre_states)
        # Build states for each level
        for idx, level in enumerate(self.levels):
            level_name = self.level_names[idx]
            states[level_name] = self.build_level_state(idx, level)

        # Add notification states
        states["NotifyFailure"] = self.build_notify_failure_state()
        states["NotifySuccess"] = self.build_notify_success_state()

        # El Excel se arma con las salidas ya unificadas: sin unificación no hay de dónde
        # leerlas. Se falla en el build en vez de ignorarlo en silencio.
        if self.alistamiento is not None and not (
            self.enable_output_unification
            and len(self.output_config.get("carpetas", [])) > 0
        ):
            raise AlistamientoConfigError(
                "'salidas.alistamiento' requiere 'salidas.aplica: true' y al menos una "
                "carpeta en 'salidas.carpetas': el alistamiento arma el Excel a partir de "
                "las salidas de la unificación."
            )
        # Y necesita un job de Glue propio: tampoco se omite en silencio.
        if self.alistamiento is not None:
            self._require_alistamiento_job()
            self._require_xlsx_unification_job()

        if self.cluster_targets:
            self.add_cluster_power_states(
                states,
                action="pause",
                entry_name="PauseRedshiftCluster",
                next_state="NotifySuccess",
                on_error="NotifyFailure",
            )
            self.add_cluster_power_states(
                states,
                action="pause",
                entry_name="PauseRedshiftClusterOnFailure",
                next_state="NotifyFailure",
                on_error="NotifyFailure",
                restore_failure=True,
            )
        # Add Glue state
        if (
            self.enable_output_unification
            and len(self.output_config.get("carpetas", [])) > 0
        ):
            # Con alistamiento, la unificación entrega al job del Excel; sin él, termina el
            # flujo como siempre (el estado queda idéntico al de antes).
            self._add_glue_job_states(
                states,
                self.build_glue_step(),
                "UnifyFilesGlueJob",
                success_next=(
                    self.ALISTAMIENTO_STEP_NAME if self.alistamiento is not None else None
                ),
            )
            if self.alistamiento is not None:
                self._add_glue_job_states(
                    states,
                    self.build_alistamiento_step(),
                    self.ALISTAMIENTO_STEP_NAME,
                )

        step_function_def = {
            "Comment": f"Definido desde blueprint {self.definition_key} en {self.definition_bucket}",
            "StartAt": "SetVariables",
            "States": states,
            "QueryLanguage": "JSONata",
        }

        return step_function_def


def build_step_function_definition(
    step_function_name: str,
    yaml_config: dict,
    nit: str,
    file_info: FileInfo,
    notifier_lambda_arn: str,
    definition_key: str,
    definition_bucket: str,
    glue_job_name: str,
    cluster_manager_lambda_arn: str = "",
    alistamiento_glue_job_name: str = "",
    glue_job_name_xlsx: str = "",
) -> dict:
    """
    Function to build a Step Function definition.

    Args:
        step_function_name (str): Name of the Step Function.
        yaml_config (dict): The YAML configuration with the Step Function definition.
        nit (str): NIT of the client.
        file_info (FileInfo): Information about the file being processed.
        notifier_lambda_arn (str): ARN of the notifier Lambda function.
        definition_key (str): Key of the YAML file in S3.
        definition_bucket (str): S3 bucket where the YAML file is located.
        glue_job_name (str): Name of the Glue job.
        cluster_manager_lambda_arn (str): ARN of the cluster on/off Lambda (optional).
        alistamiento_glue_job_name (str): Name of the Glue job that builds the Excel
            (optional; required only by products that declare `salidas.alistamiento`).
        glue_job_name_xlsx (str): Name of the Glue job that unifies the outputs in Excel mode
            (optional; required only by products that declare `salidas.alistamiento`).

    Returns:
        dict: The Step Function definition.
    """
    builder = StepFunctionDefinitionBuilder(
        step_function_name,
        yaml_config,
        nit,
        file_info,
        notifier_lambda_arn,
        definition_key,
        definition_bucket,
        glue_job_name,
        cluster_manager_lambda_arn,
        alistamiento_glue_job_name,
        glue_job_name_xlsx,
    )
    build = builder.build()
    logger.info("Step Function definition built successfully: %s", build)
    return build
