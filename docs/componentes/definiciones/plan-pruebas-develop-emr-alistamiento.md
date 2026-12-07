# Plan de pruebas en `develop`: EMR (reintentos + paso previo) y alistamiento

## Metadata

- **Documento**: Plan de verificación conjunta antes del PR
- **Estado**: Borrador; **nada de esto se ha ejecutado en AWS**. Lo único verificado hasta hoy son las pruebas unitarias del builder y la comparación de la definición generada contra el commit anterior
- **Cubre**:
  1. [Manejo de errores y reintentos](emr-manejo-errores-reintentos.md)
  2. [Paso EMR previo al Nivel 1](emr-paso-previo.md)
  3. [Alistamiento: argumentos al Glue](salidas-alistamiento.md)
  4. **Re-prueba del arranque de EMR Serverless lanzado desde el framework** (hasta hoy solo se probó con el PoC aislado)
- **YAML de prueba**: [`PP9992_emr_previo_alistamiento_example.yml`](examples/definition_examples/PP9992_emr_previo_alistamiento_example.yml)

## Por qué hay que re-probar el arranque

El PoC cross-account (`POC-STEPFUNCTION-EMR-SERVERLESS-CROSS-ACCOUNT.md`) probó una Step
Function **de prueba** con un solo estado `RunJob`. Lo que corre ahora es otra cosa: la
Step Function **dinámica** del framework, con el rol `child_batch`, `Arguments` en JSONata,
`Credentials` generado desde `emr_targets`, `Name` propio y el paso dentro de la máquina
completa. Que el PoC haya funcionado **no** prueba que el framework arranque el EMR.

## 0. Precondiciones (bloqueantes)

Tomadas de los comentarios de `develop/terraform.tfvars`; confirmar que siguen vigentes:

| # | Precondición | Si falta |
|---|---|---|
| P1 | **Trust del rol xacct** (`...-rcncr-ws5-emr-xacct`, cuenta 647096294147) incluye al rol del framework `BURoleFor-dev-651706752126-fwdynbtch-chldbtchRole`. Hoy confía solo en el rol de la SFN del PoC | `AssumeRole` falla (`AccessDenied`) antes de llegar a EMR |
| P2 | `example_job.py` subido a `s3://dev-647096294147-rcncr-ws5-emrserverless/` | El job falla al leer el `entry_point` |
| P3 | Roles `exec` y `xacct` existen en 647096294147 (el Terraform los nombra en bucket policies y KMS; AWS valida que existan) | Falla el `apply` |
| P4 | `emr_targets` activo en `develop/terraform.tfvars` (lo está: `CONTACTDATASTDR`), de modo que la Lambda builder recibe `EMR_TARGETS_JSON` | Un `tipo: emr`/`emr_previo` falla en el build con `EMRTargetError` |
| P5 | La app `00g9gc73posr6j09` se arranca sola con el job y se apaga por idle (según el PoC); no hay `StartApplication` en la máquina | Si estuviera detenida sin `auto_start`, el job no arranca |
| P6 | El rol xacct sin permissions boundary (decisión A del PoC) o boundary ampliado (B). Para producción se prefiere B | `StartJobRun` denegado por el boundary |
| P7 | El `.xlsx` **no** se generará: el Glue aún no lee los argumentos del alistamiento (tarea del DE) | Solo se verifica que los argumentos llegan al Glue |

## 1. Despliegue

El cambio del builder va en `src/` (Lambda `dynamicBatchBuilder`); no hay Terraform nuevo para
estas tres funcionalidades. Desplegar `develop` y confirmar que la Lambda tiene el código
nuevo y la variable `EMR_TARGETS_JSON`.

Archivos de prueba (todos en `examples/`, **ninguno se despliega desde el repo**):

| Archivo | Para qué |
|---|---|
| `definition_examples/PP9992_prueba_emr_solo.yml` | YAML **mínimo**: solo EMR (paso previo + un paso EMR en el nivel 1); sin Redshift, Glue ni Business Table. Cubre las secciones A, B y C |
| `definition_examples/PP9992_emr_previo_alistamiento_example.yml` | Versión completa con `salidas` y `alistamiento`; necesita SPs de Redshift y reglas OUT reales. Cubre la sección D |
| `emr-test-jobs/fail_job.py` | Siempre falla (reintentos, C1 y C2) |
| `emr-test-jobs/sleep_job.py` | Se demora (timeout, C5) |
| `emr-test-jobs/flaky_job.py` | Falla N veces y luego funciona (C7) |

Subir el YAML **manualmente** al bucket de definiciones como `PP9992.yml`; no copiarlo a
`src/dynamicProcessDefinitions/`, porque Terraform lo desplegaría en todos los ambientes.
El `.val` de prueba debe llamarse con el patrón real (`FILE_NAME_PATTERN`), por ejemplo
`pp9992pruebaemr/datval90001-1-2610.val` (mnemotécnico `datval` ya existe en `mnemotecnicos.csv`).
Cada corrida necesita un id de solicitud nuevo (`datval90002-1-2610.val`, ...).

## 2. Matriz de pruebas

Registrar en cada caso el ARN de la ejecución y el resultado.

### A. Arranque de EMR desde el framework (re-prueba)

| # | Prueba | Resultado esperado |
|---|---|---|
| A1 | Disparar el `.val` con el YAML de prueba y job sano (`example_job.py`) | `Estandarizacion` ejecuta `startJobRun.sync` y termina `SUCCEEDED`; sigue a `Nivel 1` |
| A2 | Revisar el `CreatedBy` del job run en EMR | `assumed-role/...-emr-xacct/...` (confirma `Credentials.RoleArn`) |
| A3 | Revisar el nombre del job run | `<producto>-<paquete>-<step>` saneado, ≤ 63 caracteres |
| A4 | Con la app EMR detenida, repetir A1 | El job arranca la app (P5). Anotar la latencia de arranque en frío |
| A5 | Revisar el historial de la ejecución: el estado `Estandarizacion` | `Arguments` con `ApplicationId`, `ExecutionRoleArn`, `JobDriver.SparkSubmit` y `ConfigurationOverrides` esperados |
| A6 | Si falla el assume o el permiso | Anotar el mensaje exacto y qué precondición (P1, P6) lo causa |

### B. Paso previo y placeholders

| # | Prueba | Resultado esperado |
|---|---|---|
| B1 | `EntryPointArguments` del job run (consola EMR) | `--input` = llave del `.val`, `--execution-id` = id de la solicitud, sin llaves sin resolver |
| B2 | Orden de estados en el historial | `SetVariables` → `EstandarizacionRetryInit` → `Estandarizacion` → `...ExecutionRecord` → `...ErrorCheck` → `Nivel 1` |
| B3 | `Nivel 1` arranca con el input `{jobRunId}` | Las ramas Redshift corren sin error |
| B4 | DynamoDB (tabla de eventos) | Registro `resourceName = EMRServerless` con `attempt = 1`, `maxAttempts = 4`, `jobRunId` |
| B5 | Un producto **existente** (p. ej. PP0742) | Corre igual que antes; su Step Function no tiene estados EMR |

### C. Errores y reintentos

| # | Prueba | Resultado esperado |
|---|---|---|
| C1 | Job con excepción deliberada | 4 ejecuciones, esperas ≈ 60/120/240 s, un registro DynamoDB por intento (`attempt` 1 a 4) |
| C2 | Tras agotar los reintentos | **`NotifyFailure` directo**; **el launcher recibe el fallo** (no queda esperando su task token) |
| C3 | `entry_point` inexistente | Falla. **Anotar `Error` y `Cause` reales** y si reintentó o no |
| C4 | Execution role sin permiso / `ValidationException` | No reintenta (1 sola ejecución). Si reintenta, ajustar `NON_RETRIABLE_ERROR_MARKERS` |
| C5 | `timeout_segundos: 120` con un job largo | `States.Timeout`, job run cancelado en EMR, y se reintenta |
| C6 | `max_reintentos: 0` | Sin `RetryInit`/`WaitRetry`; falla a la primera |
| C7 | Job que falla 2 veces y luego pasa | Éxito en el 3er intento; registros `attempt` 1, 2 (error) y 3 (éxito); el flujo sigue a `Nivel 1` |
| C8 | Mismo fallo en un procedimiento `tipo: emr` **dentro de un nivel** | Mismo bucle; al final `FailState` → `NotifyFailure` por el `Parallel` |

### D. Alistamiento (solo el lado builder)

| # | Prueba | Resultado esperado |
|---|---|---|
| D1 | Parámetros del job run de Glue (`UnifyFilesGlueJob`) | Incluyen `--ENABLE_ALISTAMIENTO=true`, `--ALISTAMIENTO_PLANTILLA` y `--ALISTAMIENTO_PLANTILLA_BUCKET` además de los 5 de siempre |
| D2 | El Glue actual con los argumentos extra | Corre normal y los ignora; el resultado de la unificación no cambia |
| D3 | Producto existente con unificación (PP0742) | Argumentos del Glue sin cambios (solo los 5) |
| D4 | `alistamiento.aplica: true` con `salidas.aplica: false` | El build falla con `AlistamientoConfigError`; el error llega a quien dispara |

### E. Idempotencia y no regresión

| # | Prueba | Resultado esperado |
|---|---|---|
| E1 | Correr el JAR real dos veces sobre la misma entrada | Mismas salidas, sin duplicados (contrato de idempotencia) |
| E2 | Producto Redshift sin EMR ni alistamiento | Definición y resultado idénticos a los de antes |

## 3. Qué anotar para cerrar pendientes

- Nombres reales de `Error`/`Cause` de la integración (C3, C4) → ajustar `NON_RETRIABLE_ERROR_MARKERS`.
- Latencia de arranque en frío de la app (A4) → calibrar `timeout_segundos` por defecto (hoy 7200 s, una suposición).
- Si el launcher recibe el fallo del paso previo (C2). **Es el comportamiento más importante que distingue al paso previo.**
- Si hubo precondiciones incumplidas (P1 a P7) y cuáles.

## 4. Criterio de salida

Listo para PR cuando: A1 a A3, B1 a B5, C1 a C2, C5 a C7, D1 a D3 y E2 pasan; C3 y C4 están
documentados con los errores reales; y E1 está confirmado con el responsable del JAR.
