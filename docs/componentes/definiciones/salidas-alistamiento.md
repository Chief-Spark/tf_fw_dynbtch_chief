# Alistamiento Excel (`salidas.alistamiento`)

## Metadata

- **Documento**: Bloque `alistamiento` dentro de `salidas`, el estado que lo ejecuta y lo que debe hacer su job de Glue
- **Versión**: 2.0 (job de Glue propio; la 1.0 lo ejecutaba dentro de `output_merge`)
- **Estado**: Lado **builder** implementado en la rama `feature/SLCOPRBA-1380-subtarea-emr-serverless`. El **job de Glue**, su Terraform, el permiso IAM, la variable de la Lambda y la plantilla **aún no existen**
- **Relacionado**: [Bloque de salidas](bloque-salidas-unificacion.md), guía `GUIA-IMPLEMENTACION-ALISTAMIENTO-GLUE.md`

## Resumen

El alistamiento arma el entregable Excel a partir de las salidas ya unificadas. Lo ejecuta un
**job de Glue propio**, distinto de `output_merge`, por tres razones:

- `output_merge` procesa cada carpeta por separado y en paralelo; el Excel necesita juntar
  varias salidas en un solo entregable.
- `output_merge` concatena bytes y no entiende columnas; el Excel tiene que leer los CSV.
- `output_merge` es el último paso de **todos** los productos. Cargarle `openpyxl` y más
  memoria expondría a todos a una regresión por un caso puntual.

El builder hace tres cosas: **decide si aplica** leyendo `salidas.alistamiento`, **agrega el
estado `AlistamientoGlueJob`** justo después de `UnifyFilesGlueJob`, y **le pasa los argumentos**.

Es **opt-in**: sin el bloque, o con `aplica: false`, la máquina de estados queda idéntica a la de
siempre.

## Flujo

```
Nivel N (SP + UNLOAD) -> UnifyFilesGlueJob -> AlistamientoGlueJob -> (pausa de cluster) -> NotifySuccess
                              |                      |
                              +---- cualquier error -+--> (pausa de cluster) -> NotifyFailure
```

Cada job registra su resultado en DynamoDB con su propio `resourceName` (`UnifyFilesGlueJob`,
`AlistamientoGlueJob`). Si el Excel falla, el lote falla, igual que cualquier otro paso.

> **Decisión por defecto, por confirmar con el LT:** que un fallo del Excel haga fallar el lote
> aunque los CSV ya se hayan entregado. Es la política de los demás pasos; si se quiere otra,
> es un cambio pequeño en el builder.

## Contrato del YAML

```yaml
salidas:
  aplica: true                 # obligatorio para el alistamiento
  carpetas:                    # al menos una
    - origen: (PP9992)()(.OUT1)
      cabeceras: true
      formato: csv
  alistamiento:
    aplica: true               # opt-in; ausente o false => comportamiento actual
    plantilla: Plantillas/ReconocerMaster/Esencial.json
```

| Campo                        | Requerido      | Descripción                                                                 |
|------------------------------|:--------------:|-----------------------------------------------------------------------------|
| `alistamiento.aplica`        | No (def. false)| Debe ser booleano. Un texto como `"true"` se rechaza                         |
| `alistamiento.plantilla`     | Si `aplica`    | Llave del JSON de plantilla en el bucket de definiciones. Relativa, sin `/` inicial ni `..`, termina en `.json` |

> **Es una propuesta de contrato.** Si el DE necesita más campos (nombre del archivo, destino
> del Excel, etc.), se agregan de forma compatible. Hoy se rechazan los campos desconocidos para
> que un typo no se ignore en silencio.

## Configuración del builder: nombre del job

El builder lee el nombre del job de la variable de entorno **`ALISTAMIENTO_GLUE_JOB_NAME`**
(`Settings.alistamiento_glue_job_name`), igual que `GLUE_JOB_NAME` para la unificación. Es
opcional: los productos sin alistamiento no la necesitan.

Si un YAML declara `salidas.alistamiento` y la variable está vacía, el build **falla** con
`AlistamientoConfigError` en lugar de omitir el Excel en silencio. Eso hace fallar el lote de ese
producto en `DynamicBatchBuilder`.

## Argumentos que recibe el job del Excel

El estado `AlistamientoGlueJob` recibe **14 argumentos**: los cinco de la unificación y nueve
propios. El job de unificación **no** recibe los nueve.

| Argumento                         | Valor                                                                 |
|-----------------------------------|-----------------------------------------------------------------------|
| `--OUTPUT_BASE_PREFIX`            | Carpeta de salida del producto en el result-repository (`directorio.ruta`) |
| `--FOLDER_CONFIG`                 | JSON con una entrada por salida: `folder_path`, `headers`, `extension`  |
| `--TRIGGER_KEY`                   | Llave del `.val` que disparó el lote                                   |
| `--NOMBRE_PRODUCTO`               | Producto, igual que en la unificación                                  |
| `--PAQUETE_ID`                    | Nombre del archivo sin extensión (ej. `datval617800-1001000006-2611`)  |
| `--ENABLE_ALISTAMIENTO`           | `"true"`                                                              |
| `--ALISTAMIENTO_PLANTILLA`        | La `plantilla` del YAML                                               |
| `--ALISTAMIENTO_PLANTILLA_BUCKET` | Bucket de definiciones (el mismo del YAML del producto)               |
| `--ALISTAMIENTO_EXECUTION_ID`     | Id de ejecución (del nombre del archivo)                              |
| `--ALISTAMIENTO_NIT`              | NIT del cliente (de `mnemotecnicos.csv`)                              |
| `--ALISTAMIENTO_FOLDER_PATH`      | Carpeta del insumo (ej. `PP1001000006`)                               |
| `--ALISTAMIENTO_CLIENT_ID`        | Mnemotécnico del cliente (ej. `datval`)                               |
| `--ALISTAMIENTO_BILLING_ID`       | Id de facturación (del nombre del archivo)                            |
| `--ALISTAMIENTO_YEAR_MONTH`       | Periodo (del nombre del archivo)                                      |

Los seis `--ALISTAMIENTO_*` de identidad son **los mismos valores que el framework le pasa a cada
Stored Procedure** (`CALL sp('<execution_id>', '<nit>', '<folder_path>', '<client_id>',
'<billing_id>', '<year_month>')`), tomados de las mismas fuentes por
`StepFunctionDefinitionBuilder.sp_parameters()`. Así el Excel identifica el mismo lote que
procesaron los SP.

> `sp_parameters()` y `render_stored_procedure()` leen los mismos campos pero son dos piezas de
> código separadas. Si cambia uno, hay que cambiar el otro.

Como el job es propio, el builder **siempre** le envía los nueve: puede pedirlos como
obligatorios en `getResolvedOptions`.

## Dónde están los CSV que debe leer el job

La unificación ya dejó cada salida en un archivo en el result-repository. Para cada entrada de
`FOLDER_CONFIG`:

```
folder_name = folder_path.split("/")[-1]      # ej. datval617800-1001000006-2611_PP1001000006.OUT1
llave       = f"{OUTPUT_BASE_PREFIX}/{folder_name}"            si extension es null
llave       = f"{OUTPUT_BASE_PREFIX}/{folder_name}.{extension}" si no
```

(misma fórmula que `process_folder` en `output_merge.py`). `headers` indica si la primera línea es
el encabezado. Según los SP de Reconocer, los CSV usan `;` como delimitador. En
`{OUTPUT_BASE_PREFIX}_resumen/` hay archivos `*_result.csv` de control interno: no son datos y el
job del Excel debe ignorarlos.

## Hoja "Estadísticas" (carpeta `.OUT3`)

Los siete productos de Reconocer pueden llevar, antes de las tres hojas de datos, una hoja
**Estadísticas**: título y logos, tabla de cantidades y porcentajes, siete gráficos y la tabla de Ayudas.
Es opt-in por producto y **no requiere campos nuevos en `salidas.alistamiento`**: aparece si el YAML
declara una carpeta más, `.OUT3`, con el mismo `formato: xlsx` y `cabeceras: true` que las otras.

```yaml
salidas:
  carpetas:
    - origen: (PP1001000001)()(.OUT1)
    - origen: (PP1001000001)()(.OUT2)
    - origen: (PP1001000001)()(.OUT99)
    - origen: (PP1001000001)()(.OUT3)     # estadísticas; sin esta carpeta el Excel sale con 3 hojas
```

El paso del SP `sp_<producto>_estadisticas` va en el mismo nivel que los otros tres (no depende de
ellos: recalcula la población desde las tablas `.val`, `.inc` y `mat_info_*`). Con `.OUT3` en el plan
pero sin archivo, el job falla; sin `.OUT3` nada cambia.

**CSV `.OUT3`** (`;` como delimitador, con encabezado):

```
seccion;orden;clave;etiqueta;cantidad
TABLA;1;REG_RECIBIDOS;;3852
EDAD;1;36-45;36-45;1100
CIUDAD_DIR1;1;1;BOGOTA DC;1230
CANT_TEL;1;1;;3225
```

| `seccion` | Contenido |
|---|---|
| `TABLA` | Una fila por cifra de la tabla (22 claves, ver `resources/estadisticas.json`) |
| `EDAD`, `GENERO` | Cantidad por categoría, sobre la población con validación correcta |
| `CIUDAD_TEL1`, `CIUDAD_DIR1` | Las 10 ciudades con más registros en el teléfono 1 y la dirección 1 |
| `CANT_DIR`, `CANT_TEL` | Personas con **al menos** N direcciones o teléfonos (N = 1 a 10 en Ampliado, 1 a 3 en los demás) |

El CSV solo trae cantidades. Las etiquetas de la tabla, el denominador de cada porcentaje, las
categorías fijas, los máximos por producto y el interruptor de gráficos (`productos.<PP>.graficos`)
están en `reconocer_excel/resources/estadisticas.json`; el texto de Ayudas, en `resources/ayudas.json`.

Reglas que el job aplica antes de guardar (si fallan no se deja ningún `.xlsx`):

- `REG_CON_DATOS`, `REG_SIN_DATOS` y `REG_INC` deben ser iguales al número de filas de cada hoja.
- El encabezado debe ser exactamente `seccion;orden;clave;etiqueta;cantidad` y la tabla debe traer las 22 claves.

Los gráficos son nativos de Excel y leen una hoja oculta, `Datos gráficos`, que se escribe en la misma
pasada y con los mismos valores que la tabla.

Si OUT1, OUT2 u OUT99 tiene más filas de las que caben en una hoja (1.048.576 con el encabezado),
no se genera el `.xlsx`: el job entrega los CSV (incluido OUT3) en la carpeta `<base>_<PPxxxxxxxxxx>/`
del destino, cada uno con el nombre de su hoja (`Con datos ubicación.csv`, `Sin datos de ubicación.csv`,
`Inconsistencias.csv`, `Estadísticas.csv`), y registra uno por CSV en ObjectTracking. En ese caso no se
validan las estadísticas contra las hojas. Las reglas OUT de Business_Table para esos CSV están por definir.

Limitación conocida: `DOC_REPETIDOS` sale en 0 y `REG_RECIBIDOS` es igual a `REG_PROCESADOS` porque el
archivo de duplicados (`.dup`) de PESVNO no llega al framework.

## Validaciones en el build

Fallan con `AlistamientoConfigError` al construir la Step Function (no en ejecución):

- `alistamiento` no es un objeto, o trae campos desconocidos.
- `aplica` no es booleano.
- `aplica: true` sin `plantilla`, o `plantilla` vacía, absoluta, con `..` o que no termina en `.json`.
- `aplica: true` con la unificación apagada (`salidas.aplica: false`) o sin carpetas: el Excel
  se arma con las salidas de la unificación.
- `aplica: true` sin `ALISTAMIENTO_GLUE_JOB_NAME` configurado.

## Qué falta, y de quién

| Quién | Qué |
|---|---|
| **DE** | Script del job (carpeta nueva en `src/`): leer los CSV, aplicar la plantilla, armar el `.xlsx` con `openpyxl` en modo `write_only`, manejar el límite de 1.048.576 filas por hoja y la hoja resumen |
| **DE / LT** | Dónde queda el `.xlsx`. La copia al destino con KMS y el registro en Object Tracking los hace `output_merge`, que corre **antes**. El job del Excel necesita hacer los suyos, y el `.xlsx` necesita su propia fila OUT en el CSV de Kiro |
| **CE** | En `trunk/glue.tf`: una entrada nueva en el mapa `jobs` del módulo, un `aws_s3_object` para el script y `--additional-python-modules = openpyxl==<versión>` solo en ese job. Replicar en `develop`, `qa`, `demo` y `production` |
| **CE** | En `trunk/data.tf`: hoy `glue:StartJobRun` solo está autorizado sobre el ARN del job `...-dynamic-batch-output-merge`; hay que agregar el del job nuevo |
| **CE** | En `trunk/lambda.tf`: inyectar `ALISTAMIENTO_GLUE_JOB_NAME` en el Builder |
| **CE** | Plantilla JSON por producto en el bucket de definiciones |

El builder **no valida que la plantilla exista en S3**: solo pasa la llave.

### Orden de despliegue

1. Terraform: job, permiso IAM y variable de la Lambda.
2. Builder (Lambda).
3. Los `.yml` de los productos con `salidas.alistamiento`.

Si el paso 3 llega antes que el 1 y el 2, el build de esos productos falla (sin la variable) o el
estado falla por permisos (sin el IAM).

## Pruebas

```bash
cd src/dynamicBatchBuilder
python -m pytest tests -q
```

`test_salidas_alistamiento.py`: el job de unificación no recibe los argumentos; el estado nuevo recibe
los 14; usa su propio job; los seis datos del lote coinciden con el `CALL` de los SP; cableado
(unificación -> Excel -> fin, y con pausa de cluster); fallos; productos sin alistamiento sin
estados nuevos y sin necesitar el job; validaciones.

Además se comparó la definición generada por el código anterior y por el nuevo para los 109
productos de `a_dfntns_yml_batch` (con y sin `gestionar_cluster`) y para los 7 de Reconocer sin su
bloque `alistamiento`: **todas idénticas**. Solo cambian los 7 de Reconocer con el bloque.

> El `.gitignore` del repo ignora `tests/`; estas pruebas no se versionan hoy.

## Código

| Archivo | Contenido |
|---|---|
| `domain/services/alistamiento_config.py` | `resolve_alistamiento()`, `AlistamientoConfig.glue_arguments()` |
| `domain/services/step_function_definition_builder.py` | `build_alistamiento_step()`, `_glue_task_state()`, `_add_glue_job_states()`, `sp_parameters()` y el ensamblado en `build()` |
| `config/config.py`, `handler.py` | `alistamiento_glue_job_name` (variable `ALISTAMIENTO_GLUE_JOB_NAME`) |
| `domain/exceptions.py` | `AlistamientoConfigError` |
