# Paso EMR previo al Nivel 1 (`emr_previo`)

## Metadata

- **Documento**: Paso EMR Serverless entre `SetVariables` y el primer nivel
- **Versión**: 1.0
- **Estado**: Implementado en la rama `feature/SLCOPRBA-1380-subtarea-emr-serverless`; pendiente de validar en `develop`
- **Relacionado**: [Pasos EMR Serverless](emr-serverless.md), [Manejo de errores y reintentos](emr-manejo-errores-reintentos.md)

## Resumen

Un proceso puede declarar un único paso EMR Serverless que corre **antes de todos los
niveles**. En la máquina de estados queda así:

```
SetVariables ──► [<step>RetryInit] ──► <step> ──► <step>ExecutionRecord ──► <step>ErrorCheck ──► Nivel 1 ──► ...
                                         ▲                                        │
                                         └────────────── <step>WaitRetry ◄────────┤ (reintento)
                                                                                  └──► NotifyFailure (fallo final)
```

Es la forma de ejecutar un job (p. ej. la estandarización de Reconocer) **antes** de los
niveles Redshift que consumen su resultado. Es genérico: cualquier producto puede declararlo
para lanzar su propio JAR o script Spark.

Es **opt-in**: sin `emr_previo` la Step Function es idéntica a la de siempre (se verificó
comparando la definición generada por el código anterior contra la actual para un YAML solo
Redshift).

## Cuándo usar `emr_previo` y cuándo `tipo: emr` en un nivel

| Necesidad                                                            | Usar                         |
|----------------------------------------------------------------------|------------------------------|
| El job debe terminar **antes** de cualquier nivel Redshift           | `emr_previo`                 |
| El job corre en paralelo con otros procedimientos de un nivel        | `tipo: emr` en el nivel      |
| El job depende del resultado de un nivel anterior                    | `tipo: emr` en el nivel siguiente |

Se pueden combinar ambos en el mismo YAML.

## Contrato del YAML

Un único bloque en `procesos`, con los mismos campos que un procedimiento `tipo: emr`:

```yaml
procesos:
  emr_target: CONTACTDATASTDR          # destino por defecto (también aplica a emr_previo)
  directorio:
    ruta: PP9992contactdatastdr
  emr_previo:
    step_name: Estandarizacion          # opcional; default "PasoEmrPrevio" (1 a 60 caracteres)
    emr_target: CONTACTDATASTDR         # opcional, gana sobre el del proceso
    entry_point: s3://<bucket>/contactdatastdr/main.py
    entry_point_arguments:
      - "--input"
      - "{file_key}"
      - "--execution-id"
      - "{execution_id}"
    spark_submit_parameters: "--jars s3://<bucket>/jars/libreria.jar --conf spark.executor.memory=4g"
    reintentos: { max_reintentos: 3 }   # opcional (ver doc de reintentos)
    timeout_segundos: 7200              # opcional
  niveles:
    - nivel: 1
      procedimientos:
        - step_name: "Cargar insumo"
          step_procedure: bdm_datos.sp_cargar
  salidas:
    aplica: false
```

| Campo                     | Requerido   | Descripción                                                             |
|---------------------------|:-----------:|-------------------------------------------------------------------------|
| `step_name`               | No          | Nombre del estado. Default `PasoEmrPrevio`. No puede repetir otro estado |
| `tipo`                    | No          | Si se pone, debe ser `emr`                                              |
| `emr_target`              | No          | Destino EMR. Prioridad: este campo > `procesos.emr_target` > `DEFAULT`  |
| `entry_point`             | Condicional | Obligatorio si el destino no define uno por defecto                     |
| `entry_point_arguments`   | No          | Lista de argumentos; admite [placeholders](#placeholders-en-entry_point_arguments) |
| `spark_submit_parameters` | No          | Parámetros `spark-submit` (los jars y `--class` van aquí)               |
| `reintentos`, `timeout_segundos` | No   | Ver [Manejo de errores y reintentos](emr-manejo-errores-reintentos.md)  |

Destino, `entry_point` y parámetros se resuelven igual que en un procedimiento `tipo: emr`
(ver [Modelo de resolución](emr-serverless.md#modelo-de-resolución)). Requiere el registro
`emr_targets` en Terraform; sin él el build falla con `EMRTargetError`.

## Comportamiento

**Éxito.** El Task devuelve `{jobRunId}`, se registra el intento en DynamoDB y el flujo
sigue a `Nivel 1`. El `Nivel 1` recibe ese `{jobRunId}` como input en lugar del input
original; el primer estado de cada rama Redshift (`executeStatement`) arma sus argumentos sin leer el
input, y una prueba lo verifica.

**Fallo.** Tras agotar los reintentos (o ante un error no reintentable) el flujo va
**directo a `NotifyFailure`**, con el mismo formato de error que produce un fallo de nivel
(`Error` = `<step function>|<paso>|<error>`, más `Cause`). A diferencia de un paso EMR dentro
de un nivel, aquí no hay un `Parallel` que atrape un `Fail`; un `Fail` terminaría la
ejecución sin avisar al launcher, que quedaría esperando su task token. Por eso el
`ErrorCheck` enruta él mismo a `NotifyFailure` (mismo patrón que el job Glue de unificación).

**Reintentos.** Mismo bucle que los pasos de nivel, con la variable `emrPreAttempt`.

## Placeholders en `entry_point_arguments`

El job necesita saber qué procesar y esos datos cambian en cada corrida. El builder ya los
conoce (es lo que recibe el stored procedure de Redshift), así que los argumentos admiten
`{placeholder}`. Aplica a `emr_previo` **y** a los procedimientos `tipo: emr` de los niveles.

| Placeholder      | Valor                                                    | Ejemplo (`PP9992/a.val`) |
|------------------|----------------------------------------------------------|--------------------------|
| `{file_key}`     | Llave S3 completa del archivo disparador                 | `PP9992/a.val`           |
| `{file_name}`    | Nombre del archivo con extensión                         | `a.val`                  |
| `{package_id}`   | Nombre del archivo sin extensión                         | `a`                      |
| `{execution_id}` | Id de ejecución (Bizagi)                                 | `123`                    |
| `{client_id}`    | Id de cliente del archivo (completo)                     | `cli001`                 |
| `{product_id}`   | Producto                                                 | `PP9992`                 |
| `{billing_id}`   | Id de facturación                                        | `b1`                     |
| `{year_month}`   | Año y mes (`YYYYMM`)                                     | `202610`                 |
| `{folder_path}`  | Carpeta del archivo                                      | `PP9992`                 |
| `{nit}`          | NIT del cliente                                          | (según mnemotécnico)     |
| `{output_prefix}`| `procesos.directorio.ruta`                               | `PP9992contactdatastdr`  |

Reglas:

- Solo se reconoce `{minusculas_y_guion_bajo}`. Un JSON como `{"a": 1}` no se toca.
- Un placeholder **desconocido falla en el build** (protege de typos como `{file_kay}`).
- `{{` y `}}` producen llaves literales.
- Cada argumento sigue siendo un elemento de la lista (`EntryPointArguments`): no pasa por shell.
- Solo se sustituyen en `entry_point_arguments`, no en `spark_submit_parameters`.

El framework **pasa la ubicación del insumo; no lo valida**. Que `{file_key}` apunte a lo que
el job espera (p. ej. el CSV preparado por el ETL de Validación) es contrato entre el
producto y su job.

## Validaciones en el build

Fallan con `EMRTargetError` al construir la Step Function (no en ejecución):

- `emr_previo` no es un objeto.
- `step_name` vacío, de más de 60 caracteres, o igual al de otro estado: `SetVariables`,
  `NotifyFailure`, `NotifySuccess`, `UnifyFilesGlueJob`, un `Nivel N` o cualquier
  `step_name` de procedimiento del YAML.
- `tipo` distinto de `emr`.
- Destino inexistente, falta `entry_point`, o registro `emr_targets` vacío.
- Placeholder desconocido, o argumento que no es texto.
- `reintentos`/`timeout_segundos` inválidos (`EMRRetryConfigError`).

## Alcance y límites

- **Un solo paso previo** por proceso. Si se necesitaran varios en secuencia, se extiende a
  una lista; hoy no hay caso.
- El paso previo **no recibe la salida** de nada (corre antes de todo) y **no pasa datos** a
  `Nivel 1` más allá del `jobRunId`. Se comunican por S3/Redshift.
- Se ejecuta **siempre** en cada corrida del producto que lo declara.

## Pruebas

```bash
cd src/dynamicBatchBuilder
python -m pytest tests -q
```

`test_step_function_emr_previo.py` cubre: cableado `SetVariables → paso → Nivel 1`, ruteo del
fallo a `NotifyFailure`, variable propia de reintentos, `max_reintentos: 0`, que Nivel 1 no
lea el input, retrocompatibilidad sin `emr_previo`, validaciones y placeholders.

> El `.gitignore` del repo ignora `tests/`; estas pruebas no se versionan hoy.

## Verificación conjunta en `develop` (con manejo de errores y reintentos)

Un mismo despliegue valida ambas funcionalidades. Con un YAML de prueba con `emr_previo`:

1. **Camino feliz**: el paso corre con `{file_key}` resuelto, `ExecutionRecord` registra
   `attempt = 1` y el flujo continúa a `Nivel 1`.
2. **Reintento**: job con excepción deliberada → 4 ejecuciones, esperas de 60/120/240 s, un
   registro por intento en DynamoDB y, al final, `NotifyFailure`. **Confirmar que el launcher
   recibe el fallo** (es el comportamiento que distingue al paso previo).
3. **No reintentable**: `entry_point` inexistente o execution role sin permisos → no
   reintenta; anotar el nombre real del error y ajustar `NON_RETRIABLE_ERROR_MARKERS`.
4. **Timeout**: `timeout_segundos` muy bajo → `States.Timeout`, job run cancelado, reintento.
5. **Cross-account**: si el destino usa `assume_role_arn`, confirmar `Credentials` en el Task
   y que `.sync` hace el polling.
6. **Idempotencia**: correr el job real dos veces sobre la misma entrada y comparar salidas.
7. **No regresión**: disparar un producto existente (p. ej. PP0742) y confirmar que corre
   igual que antes.

## Código

| Archivo | Contenido |
|---|---|
| `domain/services/step_function_definition_builder.py` | `build()` (inserción), `build_pre_emr_states()`, `_emr_placeholder_context()` |
| `domain/services/emr_target_resolver.py` | `render_entry_point_arguments()` |
| `domain/services/emr_retry_policy.py` | Variables `ATTEMPT_VAR` / `PRE_ATTEMPT_VAR` y política |
| `domain/schemas.py` | Campo `emr_previo` en `ProcesosConfig` |
