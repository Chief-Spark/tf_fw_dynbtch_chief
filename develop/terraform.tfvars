stage        = "dev"
region       = "us-east-1"
project_name = "fwdynbtch"
vpce         = [""]
vpce_id      = ""
env_pesvno   = "dev"
env_prcss_batch = "dev"

default_tags = {
  Environment = "dev"
  Project     = "fwdynbtch"
  ManagedBy   = "Terraform"
  CostString  = "1850.CO.135.601023"
  AppID       = "26099"
  Classification = "internal"
}

tags = {
  BusinessUnit = "MacondotekProjects"
}

# Variables de checks centralizada
disable_source_vpce_check = false
disable_source_ip_check   = false
disable_default_alarms    = false
enable_create_role        = true

# Definicion de las variables relacionadas a la base de datos Redshift
redshift_cluster_name      = "eec-aws-us-eits-procesosbatch-dev-redshift"
redshift_cluster_arn       = "arn:aws:redshift:us-east-1:651706752126:cluster:*"
redshift_database          = "dba_batch"
redshift_database_arn      = "arn:aws:redshift:us-east-1:651706752126:dbname:*/dba_batch"
redshift_database_user     = "user_sp"
redshift_database_user_arn = "arn:aws:redshift:us-east-1:651706752126:dbuser:*/user_sp"

redshift_database_neda     = "dba_nuevadatabatch"
redshift_database_neda_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbname:*/dba_nuevadatabatch"
redshift_database_user_neda_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbuser:*/user_sp"
redshift_workgroup_name_neda = "nuevadatabatch-wg"
redshift_neda_workgroup_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:workgroup/27379596-ddb1-4475-bf12-63ae350b9422"

redshift_database_hybrid     = "dba_edfbatch"
redshift_database_hybrid_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbname:*/dba_edfbatch"
redshift_database_user_hybrid_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbuser:*/user_sp"
redshift_workgroup_name_hybrid = "edfbatch-wg"
redshift_hybrid_workgroup_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:workgroup/6db02008-e6eb-406e-9e8a-3f93fb51bc7c"

# =====================================================================
# Redshift multicluster (Escenario C) - registro de destinos.
# Migracion de ALPHA/NEDA/HYBRID al nuevo flujo. Los valores son los mismos
# de las variables de arriba; se mantienen ambas por compatibilidad.
# Las claves (ALPHA/NEDA/HYBRID) son los valores validos de `pipeline` en los YML.
# =====================================================================
redshift_targets = {
  ALPHA = {
    type              = "provisioned"
    database          = "dba_batch"
    cluster_id        = "eec-aws-us-eits-procesosbatch-dev-redshift"
    user              = "user_sp"
    database_arn      = "arn:aws:redshift:us-east-1:651706752126:dbname:*/dba_batch"
    database_user_arn = "arn:aws:redshift:us-east-1:651706752126:dbuser:*/user_sp"
  }
  NEDA = {
    type              = "serverless"
    database          = "dba_nuevadatabatch"
    workgroup_name    = "nuevadatabatch-wg"
    workgroup_arn     = "arn:aws:redshift-serverless:us-east-1:651706752126:workgroup/27379596-ddb1-4475-bf12-63ae350b9422"
    database_arn      = "arn:aws:redshift-serverless:us-east-1:651706752126:dbname:*/dba_nuevadatabatch"
    database_user_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbuser:*/user_sp"
  }
  HYBRID = {
    type              = "serverless"
    database          = "dba_edfbatch"
    workgroup_name    = "edfbatch-wg"
    workgroup_arn     = "arn:aws:redshift-serverless:us-east-1:651706752126:workgroup/6db02008-e6eb-406e-9e8a-3f93fb51bc7c"
    database_arn      = "arn:aws:redshift-serverless:us-east-1:651706752126:dbname:*/dba_edfbatch"
    database_user_arn = "arn:aws:redshift-serverless:us-east-1:651706752126:dbuser:*/user_sp"
  }
  # RECONOCER - Cluster provisionado CROSS-ACCOUNT (cuenta 647096294147).
  # Requiere el rol remoto desplegado en la cuenta destino (assume_role_arn).
  RECONOCER = {
    type              = "provisioned"
    database          = "dba_rncr_batch"
    cluster_id        = "eec-aws-us-eits-reconocerbatch-dev-redshift"
    user              = "user_sp"
    assume_role_arn   = "arn:aws:iam::647096294147:role/BURoleFor-dev-647096294147-reconocerbatch-redshift-xacctRole"
    database_arn      = "arn:aws:redshift:us-east-1:647096294147:dbname:*/dba_rncr_batch"
    database_user_arn = "arn:aws:redshift:us-east-1:647096294147:dbuser:*/user_sp"
  }
}

# =====================================================================
# EMR Serverless - registro de destinos (cross-account).
# Las claves son los valores validos de `emr_target` en los YML.
# Patron PROBADO de punta a punta en el PoC cross-account del TL
# (POC-STEPFUNCTION-EMR-SERVERLESS-CROSS-ACCOUNT.md): SFN en 651706752126 ->
# Credentials.RoleArn -> rol xacct en 647096294147 -> startJobRun.sync -> job PySpark OK.
#
# ROLES (dos distintos, con funciones distintas):
#  - assume_role_arn    : rol que la Step Function ASUME en la 147 (Credentials.RoleArn). Rol xacct del framework.
#  - execution_role_arn : rol que EMR Serverless usa para CORRER el job (runtime). BURoleForEMRServerless_SPLatam.
#
# DEPENDENCIAS EXTERNAS (no requieren volver a desplegar este repo):
#  1. El xacct debe confiar en BURoleFor-dev-651706752126-fwdynbtch-chldbtchRole; sin eso el AssumeRole
#     falla con "is not authorized to assume the task state's role".
#  2. El xacct debe tener iam:PassRole sobre el execution role (SPLatam), con iam:PassedToService =
#     emr-serverless.amazonaws.com; sin este permiso StartJobRun falla en PassRole.
#  3. SPLatam debe poder leer el bucket del script (dev-647096294147-rcncr-ws5-emrserverless) y, si el job usa
#     los buckets/KMS del framework, tener S3/KMS sobre ellos (lado identidad: lo gestiona infra; este Terraform
#     solo autoriza el lado recurso: bucket policies y KMS del framework).
#  4. Subir example_job.py (raiz del bucket dev-647096294147-rcncr-ws5-emrserverless).
#  5. Los roles execution y xacct deben existir en 647096294147: este Terraform los nombra como principals en
#     las bucket policies y la KMS del framework (AWS valida que existan).
# =====================================================================
emr_targets = {
  CONTACTDATASTDR = {
    application_id  = "00g9gc73posr6j09" # reconocer-dev-emr-serverless (emr-7.1.0, arm64), pre-existente
    application_arn = "arn:aws:emr-serverless:us-east-1:647096294147:/applications/00g9gc73posr6j09"
    # Rol de EJECUCION del job (runtime), confirmado por el TL. Pre-existente (infra). Solo se referencia.
    # Su trust solo acepta a emr-serverless.amazonaws.com y ops.emr-serverless.amazonaws.com (verificado
    # el 26-oct-2026): lo usa EMR para correr el job; NO se puede asumir desde la Step Function.
    # Anterior (PoC): "arn:aws:iam::647096294147:role/BURoleFor-dev-647096294147-rcncr-ws5-emr-exec"
    execution_role_arn = "arn:aws:iam::647096294147:role/BURoleForEMRServerless_SPLatam"
    # Rol cross-account del framework que la SFN ASUME (Credentials.RoleArn), en la cuenta del EMR.
    assume_role_arn = "arn:aws:iam::647096294147:role/BURoleFor-dev-647096294147-rcncr-ws5-fwdynbtch-emr-xacct"
    # Script y dependencias del job de estandarizacion indicados por el TL.
    # Confirmar que el execution role SPLatam tenga acceso de lectura a estos objetos.
    entry_point = "s3://dev-647096294147-emrsless-reconocer-lib/scripts/classesTest.py"
    spark_submit_parameters = "--conf spark.jars=s3://dev-647096294147-emrsless-reconocer-lib/jars/address-standardization-j17-1.1.3.jar,s3://dev-647096294147-emrsless-reconocer-lib/jars/jackson-databind-2.18.9.jar,s3://dev-647096294147-emrsless-reconocer-lib/jars/jackson-core-2.18.9.jar,s3://dev-647096294147-emrsless-reconocer-lib/jars/jackson-annotations-2.18.9.jar"
    # Como el PoC: logs administrados por EMR, sin CloudWatch ni S3 adicionales.
    managed_persistence_enabled = true
    # El PoC corrio SIN Tags (no son necesarios para correr). Habilitar solo si se exigen:
    # tags = { AppID = "26099", CostString = "1850.CO.600.402014" }
    # glue_catalog_id = "<CUENTA_GLUE_CATALOG>" # solo si el job lee tablas Glue
  }
  # Estandarizacion de direcciones de Validacion (PP1001000007) con rol de ejecucion propio de Reconocer.
  # Su execution_role_arn entra solo en las bucket policies (definition/result/source) y en la KMS del framework.
  # El rol lo crea tf_rcncr_ws5_infra (SLCOPRBA-2249). CONTACTDATASTDR (SPLatam) se retira cuando este destino funcione.
  CONTACTDATASTDR_EXEC = {
    application_id              = "00g9gc73posr6j09"
    application_arn             = "arn:aws:emr-serverless:us-east-1:647096294147:/applications/00g9gc73posr6j09"
    execution_role_arn          = "arn:aws:iam::647096294147:role/BURoleFor-dev-647096294147-rcncr-ws5-fwdynbtch-emr-exec"
    assume_role_arn             = "arn:aws:iam::647096294147:role/BURoleFor-dev-647096294147-rcncr-ws5-fwdynbtch-emr-xacct"
    entry_point                 = "s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/scripts/estandarizar_direcciones.py"
    spark_submit_parameters     = "--conf spark.jars=s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/jars/address-standardization-j17-1.1.3.jar,s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-databind-2.18.9.jar,s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-core-2.18.9.jar,s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-annotations-2.18.9.jar --py-files s3://dev-651706752126-fwdynbtch-dynamic-batch-definition-repository/scripts/similitud_direcciones.py --conf spark.reconocer.bucket=dev-651706752126-fwdynbtch-dynamic-batch-result-repository"
    managed_persistence_enabled = true
  }
}
# Definicion de variables relacionadas a la tabla Dynamo de logs
dynamo_logs_table_name = "eec-aws-us-eits-procesosbatch-dev-fwdynbtch_logs"
dynamo_logs_arn        = "arn:aws:dynamodb:us-east-1:651706752126:table/eec-aws-us-eits-procesosbatch-dev-fwdynbtch_logs"

# Definicion de variables relacionadas a la llave de encriptacion DynamoDB
kms_key_arn_dynamo = "arn:aws:kms:us-east-1:651706752126:key/dee5ccd5-960d-4373-aa9a-cef3d03b99ad"

# Variables para configuración de KMS
# Nombre del rol administrador para KMS (sin prefijo ARN)
kms_administrator_role_name = "BUAdministratorAccessRole"

# Nombre del rol de infrastructure deployment para KMS (sin prefijo ARN)
kms_infrastructure_deployment_role_name = "eec-aws-infrastructure-deployment-role"

# Nombres de roles de Jenkins por stage para KMS (sin prefijo ARN)
kms_jenkins_role_name_dev  = "BURoleForJenkinsGlobalSpLatamdev"
kms_jenkins_role_name_qa   = "BURoleForJenkinsGlobalSpLatamqa"
kms_jenkins_role_name_stg  = "BURoleForJenkinsGlobalSpLatamstg"
kms_jenkins_role_name_prod = "BURoleForJenkinsGlobalSpLatampro"

# Nombres de roles de DTO por stage para KMS (sin prefijo ARN)
kms_dto_role_name_dev  = "BURoleForDTODev-NonProd"
kms_dto_role_name_qa   = "BURoleForDTOQa-NonProd"
kms_dto_role_name_stg  = "BURoleForDTOUat-NonProd"
kms_dto_role_name_prod = "BURoleForDTOProd"

##### Vars Email SES
ses_config_email_name = "batch_config_email"
ses_sender_email      = "noreply-batch-notifications@datacredito.com"
ses_recipient_emails  = ["noreply-batch-notifications@datacredito.com", "dba_splatam@experian.com"]

glue_max_workers = "2"

proc-esp-batch-project-name = "procs-espec-batch"

# ----- KMS usuarios/owners adicionales -----
# Roles adicionales con permisos completos sobre la clave (generalmente vacío a menos que se requiera administración extra)
kms_key_owners_additional = []

# Otros roles (externos al proyecto) que necesitan usar la clave (si aplica)
kms_key_users_additional = []

# Roles adicionales con acceso a los buckets S3 del framework (source-repository, result-repository)
s3_bucket_policy_additional_roles = []

# ----- Cross-account: Configuración para cargue de bases -----
# ID de la cuenta AWS de cargue de bases (usa automáticamente var.stage como prefijo)
# Dejar vacío si no se requiere acceso cross-account en este ambiente
carguedebases_account_id = "470008751117"

# Runtime y arquitecturas de Lambdas/Layers
lambda_runtime       = "python3.14"
lambda_architectures = ["arm64"]

# Reserved concurrent executions global de Lambdas (5 por defecto segun modulo; -1 sin limite reservado)
lambda_reserved_concurrency = 30

# Memory size de Lambdas (MB)
lambda_memory_main_batch_initiator            = 128
lambda_memory_source_validator                = 128
lambda_memory_builder                         = 128
lambda_memory_stored_procedure_status_updater = 128
lambda_memory_notifier                        = 128
lambda_memory_error_log_file_generation       = 128
lambda_memory_send_email_log                  = 128

# Timeouts de lambdas (en segundos)
lambda_timeout_main_batch_initiator            = 900
lambda_timeout_source_validator                = 900
lambda_timeout_builder                         = 900
lambda_timeout_stored_procedure_status_updater = 900
lambda_timeout_notifier                        = 900
lambda_timeout_error_log_file_generation       = 900
lambda_timeout_send_email_log                  = 900

# Timeouts de tareas de Step Functions (en segundos)
stepfunction_timeout_dynamic_batch_launcher  = 28800
stepfunction_timeout_dynamic_batch_collector = 1800

# ARNs de tablas DynamoDB externas para la Lambda de generación de logs de error
external_dynamo_logs_arns = ["arn:aws:dynamodb:us-east-1:651706752126:table/eec-aws-us-eits-procesosbatch-dev-upload_logs"]

output_bucket_concatenar     = "dev-470008751117-carguedebases-procs-espec-batch"
kms_output_bucket_concatenar = "arn:aws:kms:us-east-1:470008751117:key/96737a6c-5ba6-4981-9118-b5e4af704ba3"

business_table_name        = "eec-aws-us-eits-procesosbatch-dev-business"
object_tracking_table_name = "eec-aws-us-eits-procesosbatch-dev-object-tracking"

# Ejecuciones batch programadas (EventBridge → Step Function main batch).
# hora_ejecucion en hora Colombia (COT, UTC-5). dia: '*' (todos los días) o lista CSV en
# formato cron AWS (MON,TUE,WED,THU,FRI,SAT,SUN). Se pueden definir N items.
scheduled_batch_executions = [
  {
    ruta           = "PP0307/datval1780355039000-1-0000.val"
    hora_ejecucion = "15:30"
    dia            = "*"
  },
  {
    ruta           = "PP0743/datval1780355039000-1-0000.val"
    hora_ejecucion = "18:00"
    dia            = "*"
  },
  {
    ruta           = "PE0277/datval1776972640-930277-2304.val"
    hora_ejecucion = "05:00"
    dia            = "MON"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "08:00"
    dia            = "*"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "09:30"
    dia            = "*"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "11:00"
    dia            = "*"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "12:30"
    dia            = "*"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "14:00"
    dia            = "*"
  },
  {
    ruta           = "PE0273/datval1780355039000-692-0000.val"
    hora_ejecucion = "15:30"
    dia            = "*"
  }
]

# --- Splunk/Cribl: subscription filters → Kinesis de tf_prcss_batch ---
splunk_logs_enabled = true



# Compresion de salida. Misma red y mismos roles que el ECS de tf_trnfr_kr (dev).
zip_ecs_cluster_arn             = "arn:aws:ecs:us-east-1:651706752126:cluster/eec-aws-us-eits-kiro-unzip-dev-ecs"
zip_ecs_task_definition_family  = "dev-651706752126-Kiro-Zip-task"
zip_ecs_task_role_arn           = "arn:aws:iam::651706752126:role/BURoleFor-dev-651706752126-Kiro-Unzip-job"
zip_ecs_execution_role_arn      = "arn:aws:iam::651706752126:role/BURoleFor-dev-651706752126-Kiro-Unzip-exec"
zip_ecs_subnet_ids              = ["subnet-0eb88c6e62428b5e3", "subnet-0f24d81957b694d78", "subnet-03be60e58c21d9aa7"]
zip_ecs_security_group_ids      = ["sg-099bc6e09c815a997"]
zip_ecs_assign_public_ip        = "DISABLED"

