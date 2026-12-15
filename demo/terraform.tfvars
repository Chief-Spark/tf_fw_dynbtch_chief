stage        = "stg"
region       = "us-east-1"
project_name = "fwdynbtch"
vpce         = [""]
vpce_id      = ""
env_pesvno   = "uat"
env_prcss_batch = "stg"

default_tags = {
  Environment = "stg"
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
redshift_cluster_name      = "eec-aws-us-eits-procesosbatch-stg-redshift"
redshift_cluster_arn       = "arn:aws:redshift:us-east-1:311141534073:cluster:*"
redshift_database          = "dba_batch"
redshift_database_arn      = "arn:aws:redshift:us-east-1:311141534073:dbname:*"
redshift_database_user     = "user_sp"
redshift_database_user_arn = "arn:aws:redshift:us-east-1:311141534073:dbuser:*"

# NEDA Redshift Serverless
redshift_database_neda     = "dba_nuevadatabatch"
redshift_database_neda_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbname:*/dba_nuevadatabatch"
redshift_database_user_neda_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbuser:*/user_sp"
redshift_workgroup_name_neda = "nuevadatabatch-wg"
redshift_neda_workgroup_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:workgroup/f626226d-86f6-4e42-9f93-4b9e9bf40ef5"

# Hybrid Redshift Serverless
redshift_database_hybrid     = "dba_edfbatch"
redshift_database_hybrid_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbname:*/dba_edfbatch"
redshift_database_user_hybrid_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbuser:*/user_sp"
redshift_workgroup_name_hybrid = "edfbatch-wg"
redshift_hybrid_workgroup_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:workgroup/8e386875-fc3e-4029-9213-f27dfc43d159"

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
    cluster_id        = "eec-aws-us-eits-procesosbatch-stg-redshift"
    user              = "user_sp"
    database_arn      = "arn:aws:redshift:us-east-1:311141534073:dbname:*"
    database_user_arn = "arn:aws:redshift:us-east-1:311141534073:dbuser:*"
  }
  NEDA = {
    type              = "serverless"
    database          = "dba_nuevadatabatch"
    workgroup_name    = "nuevadatabatch-wg"
    workgroup_arn     = "arn:aws:redshift-serverless:us-east-1:311141534073:workgroup/f626226d-86f6-4e42-9f93-4b9e9bf40ef5"
    database_arn      = "arn:aws:redshift-serverless:us-east-1:311141534073:dbname:*/dba_nuevadatabatch"
    database_user_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbuser:*/user_sp"
  }
  HYBRID = {
    type              = "serverless"
    database          = "dba_edfbatch"
    workgroup_name    = "edfbatch-wg"
    workgroup_arn     = "arn:aws:redshift-serverless:us-east-1:311141534073:workgroup/8e386875-fc3e-4029-9213-f27dfc43d159"
    database_arn      = "arn:aws:redshift-serverless:us-east-1:311141534073:dbname:*/dba_edfbatch"
    database_user_arn = "arn:aws:redshift-serverless:us-east-1:311141534073:dbuser:*/user_sp"
  }
  # RECONOCER - Cluster provisionado CROSS-ACCOUNT (cuenta 453645298399).
  # Requiere el rol remoto desplegado en la cuenta destino (assume_role_arn).
  RECONOCER = {
    type              = "provisioned"
    database          = "dba_rncr_batch"
    cluster_id        = "eec-aws-us-eits-reconocerbatch-stg-redshift"
    user              = "user_sp"
    assume_role_arn   = "arn:aws:iam::453645298399:role/BURoleFor-stg-453645298399-reconocerbatch-redshift-xacctRole"
    database_arn      = "arn:aws:redshift:us-east-1:453645298399:dbname:*/dba_rncr_batch"
    database_user_arn = "arn:aws:redshift:us-east-1:453645298399:dbuser:*/user_sp"
  }
}

# =====================================================================
# EMR Serverless (opt-in) - registro de destinos.
# La app EMR y su execution role los crea otro repo/equipo (aqui solo se referencian).
# Las claves son los valores validos de `emr_target` en los YML.
# Si la app vive en OTRA cuenta (cuenta fw stg = 311141534073), definir assume_role_arn:
# la Step Function asume ese rol (trust a child_batch, permisos EMR + events + PassRole).
# =====================================================================
emr_targets = {
  # Estandarizacion de direcciones de Validacion (PP1001000007), mismo destino que DEV y QA.
  # App de infra reconocer-demo-emr-serverless en la cuenta Reconocer DEMO (453645298399), emr-7.1.0 arm64.
  # Roles puente y de ejecucion: tf_rcncr_ws5_infra (SLCOPRBA-2531, demo).
  # El script, los JARs y similitud_direcciones.py se suben a mano al bucket de definiciones de DEMO.
  CONTACTDATASTDR_EXEC = {
    application_id              = "00gb37kkmfjvp209"
    application_arn             = "arn:aws:emr-serverless:us-east-1:453645298399:/applications/00gb37kkmfjvp209"
    execution_role_arn          = "arn:aws:iam::453645298399:role/BURoleFor-stg-453645298399-rcncr-ws5-fwdynbtch-emr-exec"
    assume_role_arn             = "arn:aws:iam::453645298399:role/BURoleFor-stg-453645298399-rcncr-ws5-fwdynbtch-emr-xacct"
    entry_point                 = "s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/scripts/estandarizar_direcciones.py"
    spark_submit_parameters     = "--conf spark.jars=s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/jars/address-standardization-j17-1.1.3.jar,s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-databind-2.18.9.jar,s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-core-2.18.9.jar,s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/jars/jackson-annotations-2.18.9.jar --py-files s3://stg-311141534073-fwdynbtch-dynamic-batch-definition-repository/scripts/similitud_direcciones.py --conf spark.reconocer.bucket=stg-311141534073-fwdynbtch-dynamic-batch-result-repository"
    managed_persistence_enabled = true
  }
}

# Definicion de variables relacionadas a la tabla Dynamo de logs
dynamo_logs_table_name = "eec-aws-us-eits-procesosbatch-stg-fwdynbtch_logs"
dynamo_logs_arn        = "arn:aws:dynamodb:us-east-1:311141534073:table/eec-aws-us-eits-procesosbatch-stg-fwdynbtch_logs"

# Definicion de variables relacionadas a la llave de encriptacion DynamoDB
kms_key_arn_dynamo = "arn:aws:kms:us-east-1:311141534073:key/56c78a8a-f265-42d2-9802-717d1cf4569c"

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
carguedebases_account_id = "160125787052"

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
external_dynamo_logs_arns = ["arn:aws:dynamodb:us-east-1:311141534073:table/eec-aws-us-eits-procesosbatch-stg-upload_logs"]

output_bucket_concatenar = "stg-160125787052-carguedebases-procs-espec-batch"
kms_output_bucket_concatenar = "arn:aws:kms:us-east-1:160125787052:key/a6399eb5-92d6-4a3a-a9e5-efc526ee1b4e"

business_table_name        = "eec-aws-us-eits-procesosbatch-stg-business"
object_tracking_table_name = "eec-aws-us-eits-procesosbatch-stg-object-tracking"

# ----- Frontend Translator — stack OFF hasta ≥2 subnets VPC demo/stg -----
translator_frontend_alb_subnet_ids                 = []
translator_frontend_alb_scheme                     = "internal"
translator_frontend_alb_ingress_cidr_blocks        = ["10.0.0.0/8"]
translator_frontend_alb_enable_deletion_protection = true
translator_frontend_ecr_immutable                  = false
translator_frontend_ecs_desired_count              = 1
translator_frontend_ecs_cpu                        = "512"
translator_frontend_ecs_memory                   = "1024"
translator_frontend_ecs_assign_public_ip           = true
translator_frontend_container_image                = "public.ecr.aws/docker/library/nginx:alpine"

# Ejecuciones batch programadas (EventBridge → Step Function main batch).
# hora_ejecucion en hora Colombia (COT, UTC-5). dia: '*' (todos los días) o lista CSV en
# formato cron AWS (MON,TUE,WED,THU,FRI,SAT,SUN). Se pueden definir N items.
scheduled_batch_executions = [
  {
    ruta           = "PP0307/datval1780355039000-1-0000.val"
    hora_ejecucion = "14:25"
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
    hora_ejecucion = "05:30"
    dia            = "*"
  }
]

# --- Splunk/Cribl: subscription filters → Kinesis de tf_prcss_batch ---
splunk_logs_enabled = true

# Compresion de salida. Misma red y mismos roles que el ECS de tf_trnfr_kr (demo/stg).
zip_ecs_cluster_arn             = "arn:aws:ecs:us-east-1:311141534073:cluster/eec-aws-us-eits-kiro-unzip-stg-ecs"
zip_ecs_task_definition_family  = "stg-311141534073-Kiro-Zip-task"
zip_ecs_task_role_arn           = "arn:aws:iam::311141534073:role/BURoleFor-stg-311141534073-Kiro-Unzip-job"
zip_ecs_execution_role_arn      = "arn:aws:iam::311141534073:role/BURoleFor-stg-311141534073-Kiro-Unzip-exec"
zip_ecs_subnet_ids              = ["subnet-00ae40e620005f0b1", "subnet-0f3bb29d84b3771d2", "subnet-0ae926d3264fe842b"]
zip_ecs_security_group_ids      = ["sg-00bd34f4d61493f52"]
zip_ecs_assign_public_ip        = "DISABLED"
