# Manejo de errores y reintentos en pasos EMR Serverless

## Metadata

- **Documento**: Manejo de errores, reintentos y timeout de los pasos `tipo: emr` y `emr_previo`
- **Versión**: 1.0
- **Estado**: Implementado en la rama `feature/SLCOPRBA-1380-subtarea-emr-serverless`; pendiente de validar en `develop`
- **Relacionado**: [Pasos EMR Serverless](emr-serverless.md), [Paso EMR previo al Nivel 1](emr-paso-previo.md)

## Resumen

Todo paso EMR (un procedimiento `tipo: emr` dentro de un nivel, o el bloque `emr_previo`)
reintenta por defecto **3 veces** ante una falla (1 intento original + 3 reintentos = máximo
4 ejecuciones) y limita cada intento a **2 horas**. Cada intento deja su propio registro en
DynamoDB y la notificación de fallo se envía solo cuando se agotan los reintentos.

## Configuración

Campos opcionales del procedimiento (o de `emr_previo`):

```yaml
- step_name: "Estandarizar datos de contacto"
  tipo: emr
  reintentos:
    max_reintentos: 3          # 0..10. 0 = sin reintentos
    intervalo_segundos: 60     # espera antes del 1er reintento (>= 1)
    backoff: 2.0               # multiplicador (>= 1). Esperas: 60, 120, 240 s...
  timeout_segundos: 7200       # tope de CADA intento. 0 = sin tope
```

| Campo                          | Default | Notas                                                          |
|--------------------------------|:-------:|----------------------------------------------------------------|
| `reintentos.max_reintentos`    | `3`     | Reintentos **después** del original. `0` desactiva el bucle    |
| `reintentos.intervalo_segundos`| `60`    | Espera antes del primer reintento                              |
| `reintentos.backoff`           | `2.0`   | La espera n es `intervalo * backoff^(n-1)`, con tope de 900 s  |
| `timeout_segundos`             | `7200`  | `0` lo desactiva. El valor por defecto es una suposición: contrastarlo con la duración real del job |

Valores fuera de rango, de tipo incorrecto o campos desconocidos (p. ej. un typo como
`max_reintento`) hacen fallar el **build** de la Step Function con `EMRRetryConfigError`
(subclase de `EMRTargetError`), no la ejecución.

## Cómo funciona

Es un bucle explícito en la máquina de estados, no el campo `Retry` nativo de ASL:

```
<step>RetryInit      (contador de fallos = 0)
      │
      ▼
<step>               (emr-serverless:startJobRun.sync, con TimeoutSeconds)
      │ falla → Catch: contador + 1
      ▼
<step>ExecutionRecord  (DynamoDB: un registro por intento)
      │
      ▼
<step>ErrorCheck ──► <step>WaitRetry ──► <step>      (si corresponde reintentar)
      │
      ├──► fallo final  (ver "Dónde termina un fallo")
      └──► éxito        (siguiente estado)
```

Se eligió el bucle explícito porque **cada intento deja rastro en DynamoDB**. Con `Retry`
nativo, los intentos intermedios solo se ven en el historial de Step Functions. El costo son
dos estados extra por paso (`RetryInit`, `WaitRetry`) y una variable de estado con el
contador.

- **Variable del contador**: `emrAttempt` en los pasos de un nivel y `emrPreAttempt` en
  `emr_previo`. Son distintas a propósito: el paso previo vive en el scope superior y las
  ramas de los niveles en un scope interno de un `Parallel`; así no se depende de cómo
  Step Functions resuelve nombres repetidos entre scopes.
- Con `max_reintentos: 0` no se generan `RetryInit` ni `WaitRetry` y la rama queda como era
  antes de esta funcionalidad (solo se agrega el `TimeoutSeconds`).

### Qué se reintenta y qué no

Se reintenta cualquier error del Task EMR (`States.TaskFailed`, `States.Timeout`, throttling,
capacidad, errores internos del servicio), **excepto** los deterministas, que fallarían igual
en cada intento y solo suman costo. Se descartan los errores cuyo `Error` o `Cause` contengan
alguno de estos fragmentos (`NON_RETRIABLE_ERROR_MARKERS` en `emr_retry_policy.py`):

`AccessDenied`, `is not authorized`, `ValidationException`, `ResourceNotFoundException`, `States.Permissions`,
`States.Runtime`, `States.QueryEvaluationError`

Tampoco se reintenta un fallo al escribir el `ExecutionRecord` en DynamoDB: la condición
exige que el error provenga del propio Task EMR.

### Dónde termina un fallo

| Paso                                | Al agotar reintentos (o error no reintentable)                                   |
|-------------------------------------|-----------------------------------------------------------------------------------|
| Procedimiento `tipo: emr` en nivel  | `<step>FailState`; el `Parallel` del nivel lo captura y va a `NotifyFailure`      |
| `emr_previo`                        | Directo a `NotifyFailure` (no hay `Parallel`; un `Fail` terminaría sin avisar al launcher) |

### Timeout

Al vencer `timeout_segundos`, Step Functions cancela el job run (el rol necesita
`emr-serverless:CancelJobRun`, que la política actual ya incluye) y el error
(`States.Timeout`) entra al mismo flujo, es decir, **se reintenta**. Con 4 ejecuciones y 2 h
por intento, el peor caso de un job colgado es de más de 8 h; ajustar `timeout_segundos`.

## Trazabilidad en DynamoDB

Con reintentos habilitados, cada ejecución del job genera un registro en la tabla de eventos
(`resourceName = EMRServerless`, SK con `$now()`) con:

| Atributo       | Contenido                                                              |
|----------------|------------------------------------------------------------------------|
| `attempt`      | Número del intento (1 = original)                                      |
| `maxAttempts`  | Ejecuciones máximas (`max_reintentos + 1`)                             |
| `logMessage`   | Error en texto si el intento falló; `Ejecutado correctamente` si no    |
| `jobRunId`     | Id del job run (vacío si el intento no llegó a crear uno)              |

`logMessage` convierte el error con `$string(...)`: el error es un objeto `{Error, Cause}` y
un atributo `S` de DynamoDB exige texto.

## Contrato de idempotencia del job (importante)

Un reintento **vuelve a ejecutar el job completo**; el framework no limpia nada en S3. El job
debe poder correr N veces y dejar el mismo resultado:

- Escribir en un prefijo **determinista** (el mismo en cada intento) con modo `overwrite`
  (en Spark, `mode("overwrite")`; con particiones, `spark.sql.sources.partitionOverwriteMode=dynamic`).
- No acumular (`append`) sobre rutas que luego consume `output_merge`: un intento fallido a
  medias más un reintento duplicaría filas.
- No usar el número de intento ni un timestamp en la ruta de salida.

Se exige al job, y no al framework (pasar un `--attempt` o limpiar el prefijo), porque el paso
EMR es genérico: el framework no conoce las rutas de salida ni el contrato de argumentos de
cada JAR, y no tiene permisos de borrado sobre los buckets del producto.

## Alternativa evaluada: `RetryPolicy` nativo de EMR Serverless

EMR Serverless 7.1.0+ permite reintentar jobs batch con `retryPolicy.maxAttempts`
([doc de AWS](https://docs.aws.amazon.com/emr/latest/EMR-Serverless-UserGuide/jobs-resiliency.html)):
valores de 1 a 10 (1 = sin reintentos), reejecuta el job desde el principio y deja los logs de
cada intento bajo `attempts/<n>/`. La integración `startJobRun.sync` de Step Functions
expone la misma solicitud que la API de EMR, por lo que `RetryPolicy` podría pasarse en los
`Arguments`. **No se adoptó** porque:

- No reintenta el fallo de `StartJobRun` (throttling, cuotas): ocurre antes de existir el job.
- No distingue errores deterministas de transitorios ni permite backoff.
- Los intentos no quedan en DynamoDB (solo eventos de EventBridge y logs en S3).

Combinado con este bucle multiplicaría los intentos (4 × N). La aplicación de `develop` ya
usa `emr-7.1.0`, así que la opción existe si se quisiera evaluar más adelante. No se probó
contra una aplicación real.

## Pendiente de verificar en `develop`

1. **Nombres de error reales.** AWS no documenta los que emite la integración optimizada
   `emr-serverless:startJobRun.sync`; por eso se clasifica por fragmento de texto y no por
   nombre exacto. Provocar (a) un job que lance una excepción y (b) un `entry_point`
   inexistente, y revisar `Error`/`Cause` en el historial de la ejecución. Ajustar
   `NON_RETRIABLE_ERROR_MARKERS` si hace falta.
2. **Timeout.** Probar con `timeout_segundos` muy bajo: confirmar `States.Timeout`,
   cancelación del job run y reintento.
3. **Expresiones JSONata.** Se evaluaron localmente con la librería `jsonata` (13 casos de la
   condición de reintento y la espera), no en Step Functions. Confirmar en la ejecución real.
4. **Idempotencia** del JAR con su responsable.

## Pruebas

```bash
cd src/dynamicBatchBuilder
python -m pytest tests -q
```

- `test_step_function_emr_retry.py`: política (defaults, límites, validación), cableado del
  bucle, registro por intento, `max_reintentos: 0`, rama Redshift intacta.
- `test_step_function_emr_previo.py`: el mismo bucle en `emr_previo` con su propia variable.

> El `.gitignore` del repo ignora `tests/`; estas pruebas no se versionan hoy.

## Código

| Archivo | Contenido |
|---|---|
| `domain/services/emr_retry_policy.py` | Defaults, validación, marcadores no reintentables, expresiones JSONata |
| `domain/services/step_function_definition_builder.py` | `build_emr_state()`, `build_emr_execution_record_state()`, `_add_emr_retry_loop()` |
