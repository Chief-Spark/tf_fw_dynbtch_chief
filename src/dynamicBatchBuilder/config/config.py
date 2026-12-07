"""
Settings configuration for the application.
"""

from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    definition_bucket: str
    main_batch_event_table: str
    dynamic_notifier_arn: str
    step_function_role_arn: str
    glue_job_name: str
    log_level: str = "INFO"
    aws_log_level: str = "WARNING"
    aws_region: str = "us-east-1"
    stage: str
    project_name: str
    
    # Redshift - Cluster Aprovisionado (ALPHA)
    redshift_cluster_id: str
    redshift_database: str
    redshift_user: str
    
    # Redshift - Serverless (NEDA)
    redshift_workgroup_name_neda: str
    redshift_database_neda: str

    # Redshift - Serverless (HYBRID)
    redshift_workgroup_name_hybrid: str
    redshift_database_hybrid: str

    # Redshift - Registro genérico de destinos multicluster (Escenario C).
    # JSON string opcional: mapa de "nombre_pipeline" -> configuración del destino.
    # Si está vacío, el builder reconstruye ALPHA/NEDA/HYBRID desde las variables de arriba,
    # preservando el comportamiento actual sin cambios en tfvars.
    #
    # Estructura esperada por entrada:
    #   {
    #     "ALPHA":  {"type": "provisioned", "database": "...", "cluster_id": "...", "user": "..."},
    #     "NEDA":   {"type": "serverless",  "database": "...", "workgroup_name": "..."},
    #     "OTRO":   {"type": "serverless",  "database": "...", "workgroup_name": "..."}
    #   }
    # Mapea a la env var REDSHIFT_TARGETS_JSON (patrón del repo: campo -> NOMBRE_CAMPO).
    # Debe coincidir con el nombre de la env var inyectada en lambda.tf.
    redshift_targets_json: str = ""

    # EMR Serverless - Registro de destinos (opt-in).
    # JSON string opcional: mapa de "nombre_destino" -> configuración de la aplicación
    # EMR Serverless ya existente (application_id, execution_role_arn, entry_point, ...).
    # Si está vacío, no hay destinos EMR disponibles y ningún YAML puede usar pasos EMR,
    # preservando el comportamiento actual (solo Redshift/Glue).
    emr_targets_json: str = ""

    # Lambda que enciende y apaga clusters provisionados cuando el YAML
    # define procesos.gestionar_cluster. Vacío si el despliegue no la inyecta.
    cluster_manager_lambda_arn: str = ""

    # Job de Glue que arma el Excel (alistamiento). Vacío si el despliegue no lo crea: en
    # ese caso un YAML con `salidas.alistamiento` falla en el build en vez de omitir el Excel.
    # Mapea a la env var ALISTAMIENTO_GLUE_JOB_NAME; debe coincidir con lambda.tf.
    alistamiento_glue_job_name: str = ""

    # Job de Glue de la UNIFICACION en modo Excel (formato: xlsx): concatena las salidas como CSV
    # en un prefijo intermedio para que el job de alistamiento las convierta. Lo usa el paso
    # UnifyFilesGlueJob SOLO de los productos con `salidas.alistamiento`; los demas siguen usando
    # `glue_job_name`. Vacío si el despliegue no lo crea: en ese caso un YAML con alistamiento falla
    # en el build en vez de caer en silencio en el job compartido, que no tiene el modo Excel.
    # Mapea a la env var GLUE_JOB_NAME_XLSX; debe coincidir con lambda.tf.
    glue_job_name_xlsx: str = ""

    timezone: ZoneInfo = ZoneInfo("America/Bogota")
    aws_lambda_function_name: str


settings = Settings()
