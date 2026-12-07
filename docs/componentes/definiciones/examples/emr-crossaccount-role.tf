# =============================================================================
# Rol cross-account para lanzar jobs EMR Serverless desde el Framework Batch
# =============================================================================
# Este archivo se despliega en la CUENTA EMR (la que contiene la aplicación EMR
# Serverless, p. ej. Reconocer dev = 647096294147), NO en la cuenta del Framework.
#
# Es el equivalente EMR de redshift-crossaccount-role.tf. Sigue la misma estructura:
# módulo interno `eits-tf-aws-iam`, prefijo BURoleFor (lo agrega el módulo),
# permissions boundary y policy_documents como lista de JSONs.
#
# Crea un rol IAM que:
#   1. Confía en el rol `child_batch` de la cuenta del Framework (assume_role_policy),
#      para que la Step Function lo asuma vía Credentials.RoleArn del Task state.
#   2. Concede los permisos que necesita `emr-serverless:startJobRun.sync`:
#        - StartJobRun / GetJobRun / CancelJobRun / TagResource sobre la aplicación.
#        - iam:PassRole sobre el execution role del job.
#
# PROBADO: el patrón (SFN 651706752126 -> Credentials.RoleArn -> xacct 647096294147 ->
# startJobRun.sync) corrió de punta a punta en el PoC del TL
# (POC-STEPFUNCTION-EMR-SERVERLESS-CROSS-ACCOUNT.md). Allí el boundary de la cuenta
# bloqueaba emr-serverless:*, y se resolvió creando este rol SIN boundary (default).
# Nomenclatura obligatoria del nombre: BURoleFor-<stage>-<accountId>-<project>-<sufijo>.
#
# NO crea la aplicación EMR ni el execution role del job (los gestiona infra). El
# execution role del PoC es BURoleFor-dev-647096294147-rcncr-ws5-emr-exec.
#
# Del lado del Framework, el execution_role_arn de los destinos con assume_role_arn
# queda autorizado AUTOMÁTICAMENTE en las bucket policies (source/result) y en la KMS
# (emr_targets_xacct_execution_role_arns), igual que los roles xacct de Redshift.
#
# El ARN resultante (output assume_role_arn) es el valor que se coloca en
# `assume_role_arn` dentro de `emr_targets` en el Framework Batch.
#
# Requisito: acceso al módulo interno eits-tf-aws-iam (code.experian.local).
#
# Uso (Reconocer dev):
#   terraform apply -var 'stage=dev' \
#     -var 'application_id=<APPLICATION_ID_DEV>' \
#     -var 'execution_role_arn=arn:aws:iam::647096294147:role/<ROL_EJECUCION_EMR>'
#
# Uso (production con token distinto: rol local "pro", Framework "prd"):
#   terraform apply -var 'stage=pro' -var 'framework_stage=prd' ...
# =============================================================================

terraform {
  required_version = ">= 1.7.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

# Provider apuntando a la CUENTA EMR.
provider "aws" {
  region = var.region
}

data "aws_caller_identity" "current" {}

# -----------------------------------------------------------------------------
# Variables
# -----------------------------------------------------------------------------
variable "region" {
  description = "Región AWS donde vive la aplicación EMR Serverless."
  type        = string
  default     = "us-east-1"
}

variable "stage" {
  description = "Stage con el que se NOMBRA el rol local en la cuenta EMR (p. ej. dev, qa, stg, pro)."
  type        = string
}

variable "framework_stage" {
  description = <<-EOT
    Stage del AMBIENTE DEL FRAMEWORK (dev/qa/stg/prd). Indexa el mapa con el rol
    child_batch. Si se deja vacío, toma el valor de `var.stage`.

    ┌───────────────┬──────────────────┬─────────────────┐
    │ Ambiente FW   │ framework_stage  │ Cuenta Framework│
    ├───────────────┼──────────────────┼─────────────────┤
    │ develop       │ dev              │ 651706752126    │
    │ qa            │ qa               │ 124355679563    │
    │ demo          │ stg              │ 311141534073    │
    │ production    │ prd              │ 324037294240    │
    └───────────────┴──────────────────┴─────────────────┘
  EOT
  type        = string
  default     = ""

  validation {
    condition     = contains(["dev", "qa", "stg", "prd", ""], lower(var.framework_stage))
    error_message = "framework_stage debe ser dev, qa, stg o prd, o vacío para heredar de var.stage."
  }
}

variable "project_name" {
  description = "Nombre de proyecto para componer el nombre del rol (patrón del repo)."
  type        = string
  default     = "reconocerbatch"
}

variable "create_role" {
  description = "Activa la creación del rol."
  type        = bool
  default     = true
}

variable "permissions_boundary" {
  description = <<-EOT
    Nombre del permissions boundary del rol (sin ARN). Vacío = sin boundary.

    OJO: en la cuenta dev de Reconocer (647096294147), BUPolicyForBoundaryDTO permite
    `emr:*` pero NO `emr-serverless:*` (verificado con el simulador de políticas:
    StartJobRun "denegado implícitamente por un límite de permisos"). Un rol con ese
    boundary no puede lanzar jobs. Por eso el default es vacío: el rol que llama a
    emr-serverless va SIN boundary (así lo hace tf_trnsctn_nsghts_btch con su rol de
    Step Function). Si la cuenta exige boundary en roles nuevos, hay que pedir que se
    agregue `emr-serverless:*` al boundary y pasar aquí su nombre.
  EOT
  type        = string
  default     = ""
}

variable "framework_child_batch_role_arn_override" {
  description = "(Opcional) ARN del rol child_batch del Framework. Si se define, ignora el mapa por stage."
  type        = string
  default     = ""
}

variable "application_id" {
  description = "ID de la aplicación EMR Serverless de esta cuenta."
  type        = string
}

variable "execution_role_arn" {
  description = "ARN del execution role del job (se le hace PassRole). Debe confiar en emr-serverless.amazonaws.com."
  type        = string
}

variable "tags" {
  description = "Tags a aplicar al rol."
  type        = map(string)
  default     = {}
}

# -----------------------------------------------------------------------------
# Locals
# -----------------------------------------------------------------------------
locals {
  account_id = data.aws_caller_identity.current.account_id

  # Prefijo de recurso siguiendo el patrón del repo: [stage]-[account]-[project]
  resource_prefix = "${var.stage}-${local.account_id}-${var.project_name}"

  framework_stage = var.framework_stage != "" ? var.framework_stage : var.stage

  application_arn = "arn:aws:emr-serverless:${var.region}:${local.account_id}:/applications/${var.application_id}"

  # ARN COMPLETO del rol child_batch del Framework por ambiente (ver nota en
  # redshift-crossaccount-role.tf sobre tokens de stage distintos).
  framework_child_batch_role_arn_by_stage = {
    dev = "arn:aws:iam::651706752126:role/BURoleFor-dev-651706752126-fwdynbtch-chldbtchRole"
    qa  = "arn:aws:iam::124355679563:role/BURoleFor-qa-124355679563-fwdynbtch-chldbtchRole"
    stg = "arn:aws:iam::311141534073:role/BURoleFor-stg-311141534073-fwdynbtch-chldbtchRole" # demo
    prd = "arn:aws:iam::324037294240:role/BURoleFor-prd-324037294240-fwdynbtch-chldbtchRole" # production
  }

  framework_child_batch_role_arn = (
    var.framework_child_batch_role_arn_override != "" ?
    var.framework_child_batch_role_arn_override :
    lookup(local.framework_child_batch_role_arn_by_stage, local.framework_stage, "")
  )
}

check "framework_role_resolved" {
  assert {
    condition     = local.framework_child_batch_role_arn != ""
    error_message = "No se pudo resolver el rol child_batch del Framework para framework_stage='${local.framework_stage}'. Usa dev/qa/stg/prd o define framework_child_batch_role_arn_override."
  }
}

# -----------------------------------------------------------------------------
# Permisos: EMR Serverless (.sync) + PassRole + regla administrada de EventBridge
# -----------------------------------------------------------------------------
data "aws_iam_policy_document" "emr_serverless_job_run" {
  statement {
    sid    = "EMRServerlessJobRun"
    effect = "Allow"
    actions = [
      "emr-serverless:StartJobRun",
      "emr-serverless:GetJobRun",
      "emr-serverless:CancelJobRun",
      "emr-serverless:TagResource",
    ]
    resources = [
      local.application_arn,
      "${local.application_arn}/jobruns/*",
    ]
  }

  statement {
    sid       = "EMRServerlessPassExecutionRole"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [var.execution_role_arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["emr-serverless.amazonaws.com"]
    }
  }

  # NOTA: no se incluye la regla de events (StepFunctionsGetEventsForEMRServerlessJobRule).
  # El PoC cross-account del TL corrió de punta a punta con solo emr-serverless + PassRole:
  # en cross-account Step Functions hace polling del job, no usa esa regla administrada.
}

# -----------------------------------------------------------------------------
# Rol cross-account (módulo interno eits-tf-aws-iam, igual que el resto del repo)
# El módulo antepone "BURoleFor" al role_name; por eso el nombre inicia con "-".
# -----------------------------------------------------------------------------
module "iam_emr_crossaccount" {
  source               = "git::https://code.experian.local/scm/EUCES/eits-tf-aws-iam.git?ref=1.9.1"
  create_role          = var.create_role
  role_name            = "-${local.resource_prefix}-emr-xacctRole"
  role_description     = "Rol cross-account para lanzar jobs EMR Serverless desde el Framework Batch"
  permissions_boundary = var.permissions_boundary != "" ? "arn:aws:iam::${local.account_id}:policy/${var.permissions_boundary}" : ""
  policy_name          = "-${local.resource_prefix}-emr-xacctPolicy"
  policy_description   = "Permite al Framework Batch ejecutar startJobRun.sync en EMR Serverless de esta cuenta"
  tags                 = var.tags

  # Trust policy: solo el rol child_batch del Framework puede asumir este rol.
  # Opcional (endurecer): agregar Condition sts:ExternalId = ARN de la state machine,
  # ver https://docs.aws.amazon.com/step-functions/latest/dg/concepts-access-cross-acct-resources.html
  assume_role_policy = <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowFrameworkChildBatchAssume",
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Principal": { "AWS": "${local.framework_child_batch_role_arn}" }
    }
  ]
}
EOF

  policy_documents = [
    data.aws_iam_policy_document.emr_serverless_job_run.json,
  ]
}

# -----------------------------------------------------------------------------
# Outputs
# -----------------------------------------------------------------------------
output "assume_role_arn" {
  description = "ARN del rol. Colócalo en assume_role_arn del destino en emr_targets."
  value       = module.iam_emr_crossaccount.role_arn
}

output "framework_child_batch_role_arn_selected" {
  description = "ARN del rol child_batch del Framework autorizado a asumir este rol."
  value       = local.framework_child_batch_role_arn
}

output "application_arn" {
  description = "ARN de la aplicación EMR a la que da acceso este rol (úsalo en application_arn de emr_targets)."
  value       = local.application_arn
}
