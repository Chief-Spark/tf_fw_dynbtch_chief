locals {
  # ---------------------------------------------------------------------------------------
  # Prefijo PROPIO del alistamiento: scripts/alistamiento/
  #
  # El prefijo scripts/ es COMPARTIDO: el job ...-dynamic-batch-output-merge que ejecutan todos
  # los procesos lee scripts/output_merge.py, y lo que se suba alli lo corren todos al instante.
  # Por eso el job output-merge-xlsx y el job alistamiento leen sus scripts, modulos y wheels
  # de este prefijo aparte, y el job compartido queda exactamente como esta en develop.
  # ---------------------------------------------------------------------------------------
  glue_alistamiento_key_prefix = "scripts/alistamiento"
  glue_scripts_alistamiento    = "s3://${module.s3_dynamic_batch_definition_repository.s3_bucket_id}/${local.glue_alistamiento_key_prefix}"

  # Wheels de los jobs propios: reconocer_excel + openpyxl + et_xmlfile (Python puro). Se versionan
  # en src/dynamicBatchAlistamiento/libs/, igual que el ZIP de los layers.
  glue_alistamiento_libs_dir = "../src/dynamicBatchAlistamiento/libs"
  glue_alistamiento_wheels   = fileset(local.glue_alistamiento_libs_dir, "*.whl")

  # Modulos que cargan los dos jobs propios (copias propias en scripts/alistamiento/).
  glue_alistamiento_common_py_files = [
    "${local.glue_scripts_alistamiento}/object_tracking_writer.py",
    "${local.glue_scripts_alistamiento}/output_s3_utils.py",
  ]

  # Job output-merge-xlsx: concatena las salidas como CSV en un prefijo intermedio (modo Excel).
  glue_output_merge_xlsx_extra_py_files = join(",", local.glue_alistamiento_common_py_files)

  # Modulos propios del job alistamiento (src/dynamicBatchAlistamiento/), ademas de su script principal.
  glue_alistamiento_modulos = ["capacidad_excel.py", "entrega.py", "excel_output.py", "plan_excel.py", "publicacion.py"]

  # Job alistamiento (CSV -> Excel): ademas de los comunes, sus modulos y los wheels.
  # Orden estable (sort) para evitar diffs en el plan.
  glue_alistamiento_extra_py_files = join(",", concat(
    local.glue_alistamiento_common_py_files,
    [for modulo in local.glue_alistamiento_modulos : "${local.glue_scripts_alistamiento}/${modulo}"],
    [for wheel in sort(tolist(local.glue_alistamiento_wheels)) : "${local.glue_scripts_alistamiento}/libs/${wheel}"],
  ))
}

module "glue_dynamic_batch_output_merge" {
  source               = "../modules/eits-tf-aws-glue-1.3.2@398b232167c"
  create_service_role  = false
  create_cloudwatch_logs = false
  service_role_arn     = module.iam_dynamic_batch_glue.role_arn
  database_name        = "${var.stage}_${data.aws_caller_identity.current.account_id}_${var.project_name}_temp_db"
  database_description = "Base de datos dummy"
  tags                 = local.combined_tags
  jobs = {
    # JOB COMPARTIDO: lo ejecutan todos los procesos. NO MODIFICAR desde el trabajo del alistamiento.
    # Debe quedar identico a develop (script, --extra-py-files y argumentos).
    "${local.resource_prefix}-dynamic-batch-output-merge" = {
      description  = "Dynamic Batch Output Merge Job"
      glue_version = "5.0"
      max_capacity = 2
      timeout      = 360
      default_arguments = {
        "--S3_DESTINATION_BUCKET"        = module.s3_dynamic_batch_result_repository.s3_bucket_id
        "--S3_SOURCE_BUCKET"             = module.s3_dynamic_batch_result_repository.s3_bucket_id
        # Source repository bucket where PESVNO drops .val/.inc (trigger artifacts)
        "--S3_TRIGGER_BUCKET"            = module.s3_dynamic_batch_source_repository.s3_bucket_id
        "--MAX_WORKERS"                  = var.glue_max_workers
        "--BUSINESS_TABLE"               = var.business_table_name
        "--OBJECT_TRACKING_TABLE"        = var.object_tracking_table_name
        # Glue 5.0: --custom-logGroup-prefix reemplaza --continuous-log-logGroup
        "--custom-logGroup-prefix"       = "${local.resource_prefix}-glue-output-merge"
        "--DYNAMO_LOGS_TABLE"     = var.dynamo_logs_table_name
        "--extra-py-files"        = "s3://${module.s3_dynamic_batch_definition_repository.s3_bucket_id}/scripts/object_tracking_writer.py"
        # Compresion de salida. Vacios = el Glue no puede lanzar la task.
        # Si el proceso trae *.CARPETAPROCESOBATCH, el job falla hasta que
        # estos valores apunten al cluster/task de tf_trnfr_kr.
        "--ZIP_ECS_CLUSTER"          = var.zip_ecs_cluster_arn
        "--ZIP_ECS_TASK_DEFINITION"  = var.zip_ecs_task_definition_family
        "--ZIP_ECS_CONTAINER"        = var.zip_ecs_container_name
        "--ZIP_ECS_SUBNETS"          = join(",", var.zip_ecs_subnet_ids)
        "--ZIP_ECS_SECURITY_GROUPS"  = join(",", var.zip_ecs_security_group_ids)
        "--ZIP_ECS_ASSIGN_PUBLIC_IP" = var.zip_ecs_assign_public_ip
        "--ZIP_STAGING_PREFIX"       = var.zip_staging_prefix
        "--ZIP_FINAL_PREFIX"         = var.zip_final_prefix
        "--ZIP_ORIGINALES_SUBDIR"    = "Originales"
      }
      command = {
        script_location = "s3://${module.s3_dynamic_batch_definition_repository.s3_bucket_id}/scripts/output_merge.py"
        python_version  = "3"
        name            = "glueetl"
      }
      execution_property = {
        max_concurrent_runs = 30
      }
    }

    # Job output-merge-xlsx (PROPIO): copia del output_merge con el modo Excel (formato: xlsx).
    # Concatena OUT1/OUT2/OUT99/OUT3 como CSV en el prefijo intermedio <ruta>_excel/ y NO los copia ni
    # los registra: eso lo hace el job alistamiento. Lo llama el paso UnifyFilesGlueJob solo de los
    # productos con salidas.alistamiento (ver GLUE_JOB_NAME_XLSX en lambda.tf). Mismos argumentos
    # que el job compartido; cambian el script, las librerias y el prefijo de logs.
    "${local.resource_prefix}-dynamic-batch-output-merge-xlsx" = {
      description  = "Dynamic Batch Output Merge Job (formato xlsx, para alistamiento)"
      glue_version = "5.0"
      max_capacity = 2
      timeout      = 360
      default_arguments = {
        "--S3_DESTINATION_BUCKET"        = module.s3_dynamic_batch_result_repository.s3_bucket_id
        "--S3_SOURCE_BUCKET"             = module.s3_dynamic_batch_result_repository.s3_bucket_id
        # Source repository bucket where PESVNO drops .val/.inc (trigger artifacts)
        "--S3_TRIGGER_BUCKET"            = module.s3_dynamic_batch_source_repository.s3_bucket_id
        "--MAX_WORKERS"                  = var.glue_max_workers
        "--BUSINESS_TABLE"               = var.business_table_name
        "--OBJECT_TRACKING_TABLE"        = var.object_tracking_table_name
        # Glue 5.0: --custom-logGroup-prefix reemplaza --continuous-log-logGroup
        "--custom-logGroup-prefix"       = "${local.resource_prefix}-glue-output-merge-xlsx"
        "--DYNAMO_LOGS_TABLE"            = var.dynamo_logs_table_name
        "--extra-py-files"               = local.glue_output_merge_xlsx_extra_py_files
        # Compresion de salida (mismos valores que el job compartido).
        "--ZIP_ECS_CLUSTER"          = var.zip_ecs_cluster_arn
        "--ZIP_ECS_TASK_DEFINITION"  = var.zip_ecs_task_definition_family
        "--ZIP_ECS_CONTAINER"        = var.zip_ecs_container_name
        "--ZIP_ECS_SUBNETS"          = join(",", var.zip_ecs_subnet_ids)
        "--ZIP_ECS_SECURITY_GROUPS"  = join(",", var.zip_ecs_security_group_ids)
        "--ZIP_ECS_ASSIGN_PUBLIC_IP" = var.zip_ecs_assign_public_ip
        "--ZIP_STAGING_PREFIX"       = var.zip_staging_prefix
        "--ZIP_FINAL_PREFIX"         = var.zip_final_prefix
        "--ZIP_ORIGINALES_SUBDIR"    = "Originales"
      }
      command = {
        script_location = "${local.glue_scripts_alistamiento}/output_merge_xlsx.py"
        python_version  = "3"
        name            = "glueetl"
      }
      execution_property = {
        max_concurrent_runs = 30
      }
    }

    # Job alistamiento (PROPIO): corre despues de output-merge-xlsx y convierte a Excel los CSV que este
    # concateno (solo productos con formato: xlsx). Comparte la base de datos dummy del modulo.
    "${local.resource_prefix}-dynamic-batch-alistamiento" = {
      description  = "Dynamic Batch Alistamiento Job (CSV to Excel)"
      glue_version = "5.0"
      max_capacity = 2
      timeout      = 360
      default_arguments = {
        "--S3_DESTINATION_BUCKET"        = module.s3_dynamic_batch_result_repository.s3_bucket_id
        "--S3_SOURCE_BUCKET"             = module.s3_dynamic_batch_result_repository.s3_bucket_id
        # Source repository bucket where PESVNO drops .val/.inc (trigger artifacts)
        "--S3_TRIGGER_BUCKET"            = module.s3_dynamic_batch_source_repository.s3_bucket_id
        "--BUSINESS_TABLE"               = var.business_table_name
        "--OBJECT_TRACKING_TABLE"        = var.object_tracking_table_name
        # Glue 5.0: --custom-logGroup-prefix reemplaza --continuous-log-logGroup
        "--custom-logGroup-prefix"       = "${local.resource_prefix}-glue-alistamiento"
        "--DYNAMO_LOGS_TABLE"            = var.dynamo_logs_table_name
        "--extra-py-files"               = local.glue_alistamiento_extra_py_files
      }
      command = {
        script_location = "${local.glue_scripts_alistamiento}/alistamiento.py"
        python_version  = "3"
        name            = "glueetl"
      }
      execution_property = {
        max_concurrent_runs = 30
      }
    }
  }
  # Igual que en develop. No se agregan aqui los objetos de scripts/alistamiento/: si hubiera
  # cambios pendientes en esos objetos, Terraform pospondria las lecturas internas del modulo y
  # el plan podria mostrar el job compartido como "modificado" sin que lo este. Un job de Glue no
  # necesita que su script exista al crearse; solo al ejecutarse.
  depends_on = [aws_s3_object.glue_job_script, aws_s3_object.glue_object_tracking_writer]
}

# =======================================================================================
# Objetos del job COMPARTIDO (scripts/). Identicos a develop: la fuente es el output_merge.py
# original (sin modo Excel). No agregar aqui nada del alistamiento.
# =======================================================================================
resource "aws_s3_object" "glue_job_script" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "scripts/output_merge.py"
  source = "../src/dynamicBatchOutputMerge/output_merge.py"
  etag   = filemd5("../src/dynamicBatchOutputMerge/output_merge.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
    //aws_kms_key_policy.project_roles_policy
  ]
}

resource "aws_s3_object" "glue_object_tracking_writer" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "scripts/object_tracking_writer.py"
  source = "../src/dynamicBatchOutputMerge/object_tracking_writer.py"
  etag   = filemd5("../src/dynamicBatchOutputMerge/object_tracking_writer.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# =======================================================================================
# Objetos PROPIOS del alistamiento (scripts/alistamiento/). Los leen solo los jobs
# output-merge-xlsx y alistamiento.
# =======================================================================================

# Job output-merge-xlsx: script principal (copia del output_merge con el modo Excel)
resource "aws_s3_object" "glue_output_merge_xlsx_script" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/output_merge_xlsx.py"
  source = "../src/dynamicBatchAlistamiento/output_merge_xlsx.py"
  etag   = filemd5("../src/dynamicBatchAlistamiento/output_merge_xlsx.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Copia propia de object_tracking_writer.py (misma fuente que usa el job compartido en scripts/).
resource "aws_s3_object" "glue_alistamiento_object_tracking_writer" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/object_tracking_writer.py"
  source = "../src/dynamicBatchOutputMerge/object_tracking_writer.py"
  etag   = filemd5("../src/dynamicBatchOutputMerge/object_tracking_writer.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Helpers de S3 de los jobs propios (copia con KMS, borrado de partes UNLOAD, prefijo _excel)
resource "aws_s3_object" "glue_output_s3_utils" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/output_s3_utils.py"
  source = "../src/dynamicBatchOutputMerge/output_s3_utils.py"
  etag   = filemd5("../src/dynamicBatchOutputMerge/output_s3_utils.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Job alistamiento: script principal
resource "aws_s3_object" "glue_alistamiento_script" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/alistamiento.py"
  source = "../src/dynamicBatchAlistamiento/alistamiento.py"
  etag   = filemd5("../src/dynamicBatchAlistamiento/alistamiento.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Job alistamiento: modulos de la conversion OUT1/OUT2/OUT99/OUT3 -> .xlsx (o CSV) y de la entrega
resource "aws_s3_object" "glue_alistamiento_modulos" {
  for_each = toset(local.glue_alistamiento_modulos)

  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/${each.value}"
  source = "../src/dynamicBatchAlistamiento/${each.value}"
  etag   = filemd5("../src/dynamicBatchAlistamiento/${each.value}")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# excel_output.py paso a ser uno de los modulos: se renombra en el state (misma clave en S3).
moved {
  from = aws_s3_object.glue_excel_output
  to   = aws_s3_object.glue_alistamiento_modulos["excel_output.py"]
}

# Script PySpark de EMR Serverless (entry_point de emr_targets.CONTACTDATASTDR_EXEC, producto Validacion)
resource "aws_s3_object" "emr_estandarizar_direcciones_script" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "scripts/estandarizar_direcciones.py"
  source = "../src/dynamicBatchEmr/estandarizar_direcciones.py"
  etag   = filemd5("../src/dynamicBatchEmr/estandarizar_direcciones.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Modulo del script anterior (--py-files de emr_targets.CONTACTDATASTDR_EXEC)
resource "aws_s3_object" "emr_similitud_direcciones_module" {
  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "scripts/similitud_direcciones.py"
  source = "../src/dynamicBatchEmr/similitud_direcciones.py"
  etag   = filemd5("../src/dynamicBatchEmr/similitud_direcciones.py")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# JARs del job de estandarizacion (spark.jars de emr_targets.CONTACTDATASTDR_EXEC)
resource "aws_s3_object" "emr_estandarizar_direcciones_jars" {
  for_each = fileset("../src/dynamicBatchEmr/jars", "*.jar")

  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "jars/${each.value}"
  source = "../src/dynamicBatchEmr/jars/${each.value}"
  etag   = filemd5("../src/dynamicBatchEmr/jars/${each.value}")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Falla el plan si falta algun wheel (el job importa reconocer_excel y openpyxl al convertir).
resource "terraform_data" "glue_alistamiento_wheels_check" {
  lifecycle {
    precondition {
      condition = alltrue([
        for prefijo in ["reconocer_excel-", "openpyxl-", "et_xmlfile-"] :
        length([for wheel in local.glue_alistamiento_wheels : wheel if startswith(wheel, prefijo)]) == 1
      ])
      error_message = "Se espera exactamente un wheel de reconocer_excel, openpyxl y et_xmlfile en src/dynamicBatchAlistamiento/libs/. Revise que esa carpeta tenga una sola version de cada uno."
    }
  }
}

resource "aws_s3_object" "glue_alistamiento_wheels" {
  for_each = local.glue_alistamiento_wheels

  bucket = module.s3_dynamic_batch_definition_repository.s3_bucket_id
  key    = "${local.glue_alistamiento_key_prefix}/libs/${each.value}"
  source = "${local.glue_alistamiento_libs_dir}/${each.value}"
  etag   = filemd5("${local.glue_alistamiento_libs_dir}/${each.value}")
  depends_on = [
    module.s3_dynamic_batch_definition_repository,
  ]
}

# Los wheels pasaron de output_merge a alistamiento: se renombran los recursos en el state
# (misma clave en S3) para que Terraform no los destruya y los cree en el mismo apply.
moved {
  from = aws_s3_object.glue_output_merge_wheels
  to   = aws_s3_object.glue_alistamiento_wheels
}

moved {
  from = terraform_data.glue_output_merge_wheels_check
  to   = terraform_data.glue_alistamiento_wheels_check
}
