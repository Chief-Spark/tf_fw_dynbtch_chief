# Pasos EMR Serverless (`tipo: emr` / `emr_targets`)

## Metadata

- **Documento**: Pasos EMR Serverless en definiciones YAML
- **Versión**: 1.0
- **Estado**: Retrocompatible (opt-in)

## Resumen

Además de stored procedures en Redshift, un nivel del YAML puede ejecutar un **job Spark en
EMR Serverless**. La Step Function dinámica lanza el job con
`arn:aws:states:::emr-serverless:startJobRun.sync` y **espera a que termine** (mismo patrón
síncrono que el job Glue de unificación).

La aplicación EMR Serverless y su execution role **ya existen** (los crea otro repo/equipo).
Este repo solo las referencia por `application_id` y `execution_role_arn`.

Todo es **retrocompatible**: si no se define `emr_targets` en Terraform, ningún YAML puede
usar pasos EMR y el framework se comporta exactamente como antes (solo Redshift/Glue).

## Selección del tipo de paso

Cada procedimiento es Redshift **o** EMR, nunca ambos:

| `tipo`                        | Resultado                                              |
|-------------------------------|--------------------------------------------------------|
| ausente o `redshift`          | Stored procedure en Redshift (comportamiento histórico) |
| `emr` (insensible a mayúsculas) | Job Spark en EMR Serverless                            |

Pueden convivir pasos Redshift y EMR en el mismo YAML, incluso en el mismo nivel (ramas en
paralelo).

## Campos del YAML

A nivel de **proceso** (`procesos`):

| Campo        | Requerido | Descripción                                                              |
|--------------|:---------:|--------------------------------------------------------------------------|
| `emr_target` | No        | Destino EMR por defecto para los pasos `tipo: emr` del proceso           |

A nivel de **procedimiento** (`procedimientos[]`) con `tipo: emr`:

| Campo                     | Requerido | Descripción                                                         |
|---------------------------|:---------:|---------------------------------------------------------------------|
| `step_name`               | Sí        | Nombre del estado en la Step Function                               |
| `tipo`                    | Sí        | Debe ser `emr`                                                      |
| `emr_target`              | No        | Destino EMR del paso. Gana sobre el del proceso                     |
| `entry_point`             | Condicional | Script del job (ej. `s3://.../main.py`). Obligatorio si el destino no define uno por defecto |
| `entry_point_arguments`   | No        | Lista de argumentos posicionales del script. Admite placeholders de la corrida como `{file_key}` o `{execution_id}` (ver [Paso EMR previo](emr-paso-previo.md#placeholders-en-entry_point_arguments)) |
| `spark_submit_parameters` | No        | Parámetros `spark-submit` (sobrescriben los del destino)            |
| `reintentos`              | No        | Política de reintentos (ver [Reintentos y timeout](#reintentos-y-timeout)) |
| `timeout_segundos`        | No        | Tope de duración de cada intento. Default `7200`; `0` lo desactiva  |

`step_procedure` no se usa en pasos EMR.

### Ejemplo

```yaml
procesos:
  emr_target: CONTACTDATASTDR      # destino por defecto de los pasos EMR
  directorio:
    ruta: PP9992contactdatastdr
  niveles:
    - nivel: 1
      procedimientos:
        - step_name: "Crear tabla insumo"        # Redshift (sin 'tipo')
          step_procedure: bdm_datos.sp_cargar_par
    - nivel: 2
      procedimientos:
        - step_name: "Estandarizar datos de contacto"
          tipo: emr
          entry_point: "s3://bucket-artifacts/contactdatastdr/main.py"
          spark_submit_parameters: "--conf spark.executor.cores=4 --conf spark.executor.memory=8g"
          entry_point_arguments:
            - "--input"
            - "s3://.../mergeTemp/entrada/"
            - "--output"
            - "s3://.../mergeTemp/salida/"
  salidas:
    aplica: false
```

El ejemplo es ilustrativo: la definición real del producto se agrega cuando se conozcan el
script y los parámetros del job.

## Modelo de resolución

**Destino** (prioridad):

1. `emr_target` del **procedimiento**.
2. `emr_target` del **proceso**.
3. Destino llamado **`DEFAULT`**, si existe en el registro.

**Valores del job** (prioridad): lo definido en el procedimiento del YAML gana sobre lo
definido en el destino (`entry_point`, `spark_submit_parameters`). `entry_point_arguments`
solo se toma del YAML.

La comparación de nombres es **insensible a mayúsculas**.

## Configuración de destinos (Terraform)

Se define el mapa `emr_targets` en `terraform.tfvars`. Las **claves** son los valores válidos
de `emr_target` en los YAML.

```hcl
emr_targets = {
  CONTACTDATASTDR = {
    application_id          = "00abcdefghij1234"
    execution_role_arn      = "arn:aws:iam::<CUENTA>:role/<rol-ejecucion-emr>"
    application_arn         = "arn:aws:emr-serverless:us-east-1:<CUENTA>:/applications/00abcdefghij1234"  # opcional
    entry_point             = "s3://bucket-artifacts/contactdatastdr/main.py"                              # opcional
    spark_submit_parameters = "--conf spark.executor.cores=4"                                              # opcional
  }
}
```

| Campo                     | Requerido | Uso                                                       |
|---------------------------|:---------:|-----------------------------------------------------------|
| `application_id`          | Sí        | Se envía al job (`ApplicationId`)                         |
| `execution_role_arn`      | Sí        | Se envía al job (`ExecutionRoleArn`) y se usa en `PassRole` |
| `application_arn`         | No        | Solo permisos IAM (acota recursos). **No** va a la Lambda |
| `entry_point`             | No        | Valor por defecto del script                              |
| `spark_submit_parameters` | No        | Valor por defecto de parámetros spark-submit              |

Campos opcionales adicionales:

| Campo                        | Uso                                                                                  |
|------------------------------|--------------------------------------------------------------------------------------|
| `assume_role_arn`            | **Cross-account.** Rol de la cuenta de la app EMR que la Step Function asume         |
| `tags`                       | Mapa de tags del job (`Tags`), ej. `AppID`, `CostString`                             |
| `cloudwatch_logging_enabled` | Logs `SPARK_DRIVER`/`SPARK_EXECUTOR` a CloudWatch (`ConfigurationOverrides`)         |
| `s3_log_uri`                 | Logs del job a S3 (`ConfigurationOverrides`)                                         |
| `glue_catalog_id`            | Cuenta dueña del Glue Data Catalog (solo si el job lee tablas Glue cross-account)    |

`application_id` y `execution_role_arn` se validan en Terraform (`variables.tf`).

### Cross-account (aplicación EMR en otra cuenta)

Si se define `assume_role_arn`, el Task state lleva `Credentials.RoleArn` (campo del estado,
**no** de `Arguments`) y Step Functions asume ese rol para lanzar el job **y** para el
polling del `.sync`. Requisitos:

- **Rol remoto** (en la cuenta EMR, `assume_role_arn`):
  - Trust hacia el rol `child_batch` de este framework (se puede acotar con `sts:ExternalId`
    = ARN de la state machine, ver [doc de AWS](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-access-cross-acct-resources.html)).
  - Permisos `emr-serverless:StartJobRun/GetJobRun/CancelJobRun/TagResource` e `iam:PassRole`
    sobre el `execution_role_arn`. No hacen falta permisos de events: el PoC cross-account
    del TL corrió de punta a punta sin ellos (en cross-account el `.sync` hace polling).
  - **Sin permissions boundary** (el boundary de la cuenta EMR no incluye `emr-serverless:*`),
    o con el boundary ampliado vía infra.
  - Nombre con la nomenclatura obligatoria `BURoleFor-<stage>-<accountId>-<project>-<sufijo>`.
- **Este repo** agrega al `child_batch` solo `sts:AssumeRole` sobre ese rol
  (`EMRServerlessAssumeCrossAccountRole`). Los permisos EMR/events/PassRole locales no se
  otorgan para destinos cross-account.
- **Buckets y KMS del framework (automático).** El `execution_role_arn` de cada destino con
  `assume_role_arn` se autoriza dinámicamente, igual que los roles xacct de Redshift:
  - bucket `source-repository`: lectura (`AllowEmrTargetsCrossAccountRead`).
  - bucket `result-repository`: lectura y escritura (`AllowEmrTargetsCrossAccountRW`).
  - KMS del framework: como usuario de la llave (`kms.tf` / `kms_policy.tf`).

  No hace falta listarlo en `s3_bucket_policy_additional_roles` ni `kms_key_users_additional`.
  Esto solo cubre las **bucket policies y la key policy**. El execution role también necesita
  permisos S3/KMS en su propia policy IAM (lo gestiona el equipo dueño de EMR).
- **Plantilla del rol remoto:** [`examples/emr-crossaccount-role.tf`](examples/emr-crossaccount-role.tf)
  (se despliega en la cuenta EMR; el output `assume_role_arn` es el valor para `emr_targets`).
  No crea la aplicación EMR ni el execution role.

## Cómo funciona internamente

- **Terraform** serializa `emr_targets` (sin `application_arn`) a la variable de entorno
  `EMR_TARGETS_JSON` de la Lambda `dynamicBatchBuilder`, solo si el mapa no está vacío.
- **La Lambda builder** (`emr_target_resolver.py`) carga el registro y arma los `Arguments`:
  `ApplicationId`, `ExecutionRoleArn`, `JobDriver.SparkSubmit` (`EntryPoint`,
  `EntryPointArguments`, `SparkSubmitParameters`) y `Name`.
- **`Name`** del job: `<product_id>-<nombre_archivo>-<step_name>`, con caracteres no
  permitidos reemplazados por `_` y máximo 63 caracteres.
- **Rama generada** por paso EMR:
  `<step>RetryInit` → `<step>` (`startJobRun.sync`) → `<step>ExecutionRecord` (DynamoDB) →
  `<step>ErrorCheck` → `<step>End`, `<step>FailState` o `<step>WaitRetry` (vuelve a `<step>`).
  Con `max_reintentos: 0` no hay `RetryInit` ni `WaitRetry`. A diferencia de Redshift, no hay
  `StoredProcedureRecord` ni `DescribeStatement`.
- **Trazabilidad**: `ExecutionRecord` escribe en la tabla de eventos con
  `resourceName = EMRServerless` y el `jobRunId`.
- **Errores**: si el job falla, el `Catch` del estado EMR enruta a `ExecutionRecord` y el
  `ErrorCheck` decide: reintenta (ver siguiente sección) o termina en `FailState`; el nivel
  (`Parallel`) lo captura y notifica fallo solo cuando se agotan los reintentos.

## Reintentos y timeout

Todo paso `tipo: emr` reintenta por defecto **3 veces** (máximo 4 ejecuciones) y limita cada
intento a **2 horas**; cada intento queda registrado en DynamoDB. Configuración, criterio de
qué se reintenta, contrato de idempotencia del job y alternativa evaluada (`RetryPolicy`
nativo de EMR) en [Manejo de errores y reintentos](emr-manejo-errores-reintentos.md).

## Paso EMR previo al Nivel 1

Además de los procedimientos dentro de un nivel, un proceso puede declarar `emr_previo`: un
paso EMR que corre entre `SetVariables` y `Nivel 1`. Ver [Paso EMR previo](emr-paso-previo.md).

## Permisos IAM (se agregan al rol `child_batch` solo si hay destinos)

Política `aws_iam_role_policy.child_batch_emr_targets_dynamic` (`iam.tf` / `data.tf`):

Para destinos **same-account** (sin `assume_role_arn`):

| Sid                               | Acciones                                                                                                  | Recurso                                                              |
|-----------------------------------|-----------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------|
| `EMRServerlessJobRun`             | `StartJobRun`, `GetJobRun`, `CancelJobRun`, `GetApplication`, `StartApplication`, `TagResource`            | `application_arn` (+ `/jobruns/*`), o `/applications/*` de la cuenta si no se define |
| `EMRServerlessSyncEventsRule`     | `events:PutTargets`, `events:PutRule`, `events:DescribeRule`                                              | Regla `StepFunctionsGetEventsForEMRServerlessJobRule`                |
| `EMRServerlessPassExecutionRole`  | `iam:PassRole` (condición `iam:PassedToService = emr-serverless.amazonaws.com`)                            | Los `execution_role_arn` de los destinos                             |

Requisitos del lado del **execution role** (lo gestiona el equipo dueño de EMR): trust con
`emr-serverless.amazonaws.com` y acceso a S3/KMS de los buckets que lee y escribe el job.

## Errores frecuentes

- **`El destino EMR 'X' no existe en el registro`** (`EMRTargetError`): el `emr_target` no
  coincide con una clave de `emr_targets`, o el mapa está vacío y se usó `tipo: emr`.
- **`No se definió 'entry_point'`**: ni el YAML ni el destino definen el script.
- **`EMR_TARGETS no es un JSON válido`**: revisa el `jsonencode` generado por Terraform.
- **El estado EMR falla por `AccessDenied` al esperar el job**: falta el statement
  `EMRServerlessSyncEventsRule` (necesario para el patrón `.sync`).
- **`AccessDenied` en `iam:PassRole`**: el `execution_role_arn` del YAML/destino no está en
  `emr_targets`, o el rol no confía en `emr-serverless.amazonaws.com`.
- **La aplicación está detenida**: la aplicación debe tener `auto_start` habilitado
  (o se arranca con `StartApplication`, permitido en la política).

## Pruebas

Tests unitarios en `src/dynamicBatchBuilder/tests/`:

```bash
cd src/dynamicBatchBuilder
python -m pytest tests -q
```

- `test_emr_target_resolver.py`: carga del registro, prioridad de destinos y `Arguments`.
- `test_step_function_emr.py`: definición de la Step Function (rama EMR, mezcla con
  Redshift, errores y retrocompatibilidad sin `EMR_TARGETS_JSON`).
- `test_step_function_emr_retry.py`: política de reintentos/timeout, cableado del bucle,
  validación de configuración y que la rama Redshift no cambia.
- `test_step_function_emr_previo.py`: paso `emr_previo`, placeholders y validaciones.
