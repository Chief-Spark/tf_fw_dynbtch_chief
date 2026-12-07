# Contexto para IA — Pruebas de concepto Ítems 2 y 3 (framework batch sobre Redshift)

Úsalo como instrucciones de proyecto (por ejemplo, copiado a `CLAUDE.md`, `AGENTS.md` o pegado al inicio de la conversación) en el repositorio `tf_fw_dynbtch`.

## 1. Rol y objetivo

Eres un asistente de desarrollo que ayuda a ejecutar dos pruebas de concepto (PoC) sobre el framework batch dinámico que dispara consultas en Amazon Redshift.

- **Ítem 2 — Capturar y tratar consultas sobre tablas de scores.** Demostrar que se puede capturar cada consulta que toca una tabla de scores (cuándo, quién, qué proceso, qué datos, cuántos registros) y saber qué hacer con ella según su origen.
- **Ítem 3 — Generación de huellas de consulta.** Demostrar que un indicador del batch decide si se generan huellas de consulta, solo con las personas válidas, y saber cómo tratar cada caso.

Las integraciones y el envío de datos a otros equipos están **fuera de alcance** por ahora: se hablan al final con las demás personas y con la estructura que ellas pidan.

## 2. Alcance y restricciones

- Todo se trabaja en el clúster aprovisionado **ALPHA**, en ambientes **no productivos** (develop y qa). NEDA, HYBRID (serverless) y cross-account quedan fuera.
- No modificar el flujo de producción. Los componentes de la PoC se crean aparte (Lambda y tabla de prueba), sin tocar el `StatusUpdater` actual.
- Los procedimientos almacenados (stored procedures) **no están en este repositorio**; los mantiene el equipo de datos. Si una tarea los requiere, genera el SQL propuesto como archivo aparte para que ese equipo lo revise; no asumas que puedes desplegarlo.
- Desde un evento no se puede detener ni modificar una consulta antes de que corra (un bloqueo previo se logra con permisos). La PoC **captura y trata**, no bloquea.
- No inventes campos, tablas ni nombres. Lo que no esté en este documento o en el código, márcalo como "por validar" y pregunta.

## 3. Cómo funciona hoy el framework (verificado en el código)

- Una Lambda (`src/dynamicBatchBuilder`) lee un YAML de definición de proceso desde S3 y construye una Step Function dinámica.
- Cada paso de procedimiento llama a `arn:aws:states:::aws-sdk:redshiftdata:executeStatement` con `WithEvent: true`. Los argumentos salen de `build_redshift_arguments` en `src/dynamicBatchBuilder/domain/services/redshift_target_resolver.py`.
- El destino por defecto es **ALPHA** (clúster aprovisionado) con un `DbUser` fijo tomado de la configuración. **No se envía `StatementName` ni `query_group`.** (La documentación del repo describe un prefijo `DynamicBatch_`, pero el código no lo usa.)
- Cada procedimiento se invoca como `CALL esquema.procedimiento(...)` con los parámetros estándar: `execution_id`, `nit`, `folder_path`, `client_id`, `billing_id`, `year_month`.
- Tras ejecutar, `step_function_definition_builder.py` guarda en DynamoDB (tabla `MAIN_BATCH_EVENT_TABLE`, variable de Terraform `dynamo_logs_table_name`) un registro por statement:
  - `PK = "StatementId"`, `SK = <statementId>`
  - atributos: `executionUUID`, `fullPath`, `sql`, `taskToken`, `createdDate`
  - y un registro de ejecución por paso: `PK = <productId>`, `SK = <mainBatchUUID>#RedshiftData#<timestamp>`, con `bizagiID`, `clientID`, `stateMachineExecutionArn`, `logMessage`.
- La regla de EventBridge (`trunk/eventbridge.tf`) captura `source = aws.redshift-data` y `detail-type = Redshift Data Statement Status Change`, **sin filtros** de estado ni de nombre, y llama a la Lambda `dynamicBatchStoredProcedureStatusUpdater`.
- El `StatusUpdater` (`src/dynamicBatchStoredProcedureStatusUpdater`) valida solo `statementId` y `state` (`domain/schemas.py`), busca el registro por statementId en DynamoDB y envía éxito o fallo a la Step Function con el `taskToken`. No guarda duración, filas ni id de consulta de Redshift.
- El esquema del YAML (`src/dynamicBatchBuilder/domain/schemas.py`, clase `ProcesosConfig`) ya tiene un patrón de indicador opcional: `gestionar_cluster: bool = False`, sin efecto si falta.
- Infraestructura: Terraform en `trunk/`; variables por ambiente en `develop/`, `qa/`, `demo/` y `production/`; pipeline en `.jenkins.yml`.

## 4. Diseño conceptual de la PoC del Ítem 2

### 4.1 Puntos de captura

| Punto | Qué ve | Qué cubre |
| --- | --- | --- |
| 1. Al lanzar (framework) | El CALL y sus parámetros; el statementId ya se guarda | Solo lo que lanza el framework |
| 2. Al terminar (evento de Data API) | Estado final, id de consulta, filas y principal, según el ejemplo de AWS (**confirmar en un evento real**) | Solo lo que pasa por Data API con `WithEvent` |
| 3. En la base (registro de actividad de usuario hacia CloudWatch) | Texto de cada consulta, usuario y hora, antes de ejecutarse; llega en menos de 2 minutos | Toda consulta, incluidas las que no son del framework. Requiere audit logging y el parámetro `enable_user_activity_logging` |
| 4. Historial del motor (`SYS_QUERY_HISTORY`) | Tiempos, estado y filas devueltas | Toda consulta; completa lo que el punto 3 no trae |

Para reaccionar en el punto 3, un Lambda se suscribe al grupo de logs de CloudWatch con un filtro por el nombre de la tabla de scores.

### 4.2 Clasificación de cada consulta

| Clase | Cómo se reconoce | Qué se hace |
| --- | --- | --- |
| A. Consulta del framework | El statementId existe en la tabla de eventos de DynamoDB, o el texto es un CALL con un `execution_id` conocido | Atribuir al batch y suscriptor (`nit`, `client_id`, `billing_id`), registrar estado y filas, sumar al consumo |
| B. Fuera del framework sobre una tabla de scores | El texto nombra la tabla de scores y no hay statementId ni `execution_id` | Registrar como no atribuida con usuario y hora, alertar para revisión, no sumar al consumo facturable hasta clasificarla |
| C. Fallida o abortada | Estado `FAILED` o `ABORTED` | Registrar con el error; no contar scores entregados |
| D. De sistema o mantenimiento | Usuario de servicio, o no toca una tabla de scores | Ignorar |
| E. Evento repetido o reintento | El mismo statementId ya fue registrado | No volver a contar; actualizar solo si cambió el estado |

**Punto crítico a resolver con la PoC:** cómo se ve en la base una consulta interna de un procedimiento sobre la tabla de scores y cómo se enlaza con el CALL que la originó. No asumas la respuesta; se mide en HU-2.4 y HU-2.7.

## 5. Diseño conceptual de la PoC del Ítem 3

Casos que deben tratarse:

| Caso | Qué debe pasar |
| --- | --- |
| Indicador inactivo o ausente | No se genera nada; el batch se comporta igual que hoy |
| Indicador activo y persona válida | Se genera la huella y se registra: cuándo, batch, proceso y persona |
| Indicador activo y persona no válida | No se genera huella; se cuenta como descartada |
| Indicador activo y ninguna persona válida | No se genera huella; se registra cero y se decide si se notifica |
| Falla al generar las huellas | Se registra el error; el batch falla o continúa con alerta, según se decida |
| Reintento del mismo batch | No se duplican las huellas |

Propuesta de diseño: un booleano opcional en el YAML (nombre por definir, por ejemplo `generar_huellas`), falso por defecto, junto a `gestionar_cluster`. El builder agrega un paso con `build_redshift_state` solo cuando es verdadero, así hereda Data API, `WithEvent`, el registro en DynamoDB y la trazabilidad del Ítem 2. Las personas válidas saldrían de la tabla de válidos que carga `sp_cargar_validos` (**por confirmar con negocio**). El flujo actual de huellas **no está en este repositorio**; su interfaz y su dueño están por confirmar.

## 6. Historias de usuario

Tiempos en horas de trabajo efectivo con desarrollo asistido por IA; no incluyen esperas de terceros.

### Ítem 2 (27 h)

| HU | Historia | Tareas | Criterio de aceptación | h |
| --- | --- | --- | --- | --- |
| HU-2.1 | Como equipo de datos, quiero fijar el alcance de la prueba | Elegir una tabla de scores de ALPHA no productivo, un procedimiento y un batch de prueba; documentarlos | Tabla, procedimiento y batch elegidos y documentados | 2 |
| HU-2.2 | Como responsable de gobierno, quiero que la base registre cada consulta | Activar audit logging hacia CloudWatch y `enable_user_activity_logging` en no productivo; coordinar reinicio si se requiere; verificar los logs | Una consulta de prueba aparece en el grupo de logs | 3 |
| HU-2.3 | Como responsable del framework, quiero conocer el evento de Data API | Ejecutar el batch de prueba; extraer el evento de los logs del StatusUpdater; anotar los campos | Evento real documentado con sus campos | 2 |
| HU-2.4 | Como responsable de gobierno, quiero probar cuatro escenarios | (1) batch del framework que consulta scores, (2) consulta de un usuario desde el editor, (3) batch cuyo procedimiento falla, (4) mismo evento reenviado; registrar qué aparece en el log de auditoría, el evento y `SYS_QUERY_HISTORY` | Bitácora por escenario y por punto de captura | 4 |
| HU-2.5 | Como responsable del framework, quiero una base técnica de prueba | En develop: tabla DynamoDB de prueba, Lambda clasificador vacío, suscripción al grupo de logs con filtro por la tabla de scores, regla de EventBridge de prueba; desplegar con Terraform | Un evento y una línea de log llegan al Lambda | 4 |
| HU-2.6 | Como Facturación, quiero que cada consulta se clasifique | Implementar las reglas A a E; escribir un registro con la clase, idempotente por statementId; pruebas unitarias por regla | Cada escenario de HU-2.4 produce un registro con la clase esperada | 6 |
| HU-2.7 | Como responsable de gobierno, quiero medir la prueba | Comparar clase esperada contra obtenida; medir el tiempo entre consulta y registro; verificar si se ve la consulta interna y cómo se enlaza con su CALL; listar atributos faltantes (filas, personas únicas) | Tabla de esperado contra obtenido y lista de faltantes | 3 |
| HU-2.8 | Como equipo de datos y Arquitectura, quiero decisiones escritas | Decidir qué puntos de captura se quedan, dónde se calculan filas y personas únicas, qué hacer con la clase B y cuánto se conserva el historial; informe corto | Informe con decisiones, listo para hablar con otros equipos | 3 |

### Ítem 3 (21 h)

| HU | Historia | Tareas | Criterio de aceptación | h |
| --- | --- | --- | --- | --- |
| HU-3.1 | Como negocio, quiero fijar la regla de "válido" | Reunión; revisar de 3 a 5 ejemplos reales, válidos y no válidos; dejar la regla escrita | Regla escrita con ejemplos aprobados | 2 |
| HU-3.2 | Como responsable del framework, quiero un indicador en el YAML | Agregar un booleano con valor por defecto falso a `ProcesosConfig`; pruebas unitarias con y sin el indicador | Un YAML con y sin el indicador se valida bien | 2 |
| HU-3.3 | Como responsable del framework, quiero que el builder agregue el paso de huellas solo con el indicador activo | Agregar el paso con `build_redshift_state` si es verdadero; prueba de regresión: con falso, la definición generada es idéntica a la actual | El paso aparece solo con el indicador activo y la regresión pasa | 5 |
| HU-3.4 | Como equipo de datos, quiero un procedimiento mínimo de huellas | En ALPHA no productivo: procedimiento que genere huellas desde la tabla de válidos hacia una tabla de prueba, con los parámetros estándar | El procedimiento corre y llena la tabla de prueba | 3 |
| HU-3.5 | Como responsable del framework, quiero un proceso de prueba en develop | YAML de prueba con el indicador, subido al bucket de definiciones de develop; desplegar el builder por el pipeline | El proceso de prueba se construye y corre en develop | 2 |
| HU-3.6 | Como responsable de gobierno, quiero ejecutar los seis casos | Ejecutar los seis casos de la sección 5; comparar esperado contra obtenido; confirmar que el clasificador de HU-2.6 reconoce el CALL de huellas | Los seis casos se comportan como se espera y el CALL queda clasificado | 4 |
| HU-3.7 | Como negocio y equipo del framework, quiero decisiones y un borrador de contrato | Decidir nombre del indicador, punto de inserción (final de la Fase 3 o durante la Fase 4) y comportamiento ante falla; borrador de la estructura de salida de la huella | Decisiones escritas y borrador listo para revisión | 3 |

### Cierre

HU-4.1 (sin tiempo asignado): presentar los informes de HU-2.8 y HU-3.7 a Facturación, Arquitectura, el dueño del flujo de huellas y otros equipos, recoger la estructura que pide cada uno y estimar la integración.

## 7. Reglas de trabajo para la IA

1. Antes de escribir código, lee los archivos citados en la sección 3 y confirma que siguen como se describe.
2. Trabaja una historia a la vez, en orden. Al terminar una, di qué cambió, qué probaste y qué quedó por validar.
3. Cambios mínimos y aislados: no refactorices código existente ni cambies el comportamiento de producción.
4. Todo cambio de código lleva pruebas unitarias. Los cambios del builder (HU-3.2 y HU-3.3) llevan además una prueba de regresión que compare la definición generada antes y después.
5. Escrituras idempotentes: EventBridge puede entregar el mismo evento más de una vez.
6. No copies el `taskToken` ni otros datos sensibles a tablas nuevas.
7. Infraestructura solo con Terraform en `trunk/` y variables por ambiente; no cambies recursos a mano ni toques `production/`.
8. Si algo depende de un tercero (procedimientos, flujo de huellas, reinicio del clúster, reuniones), no lo simules: deja el SQL, el texto o la pregunta listos y señálalo.
9. Cuando una suposición de este documento no se cumpla en el código o en los datos reales, detente y repórtalo en lugar de adaptar el diseño en silencio.

## 8. Definición de terminado

- Ítem 2: los cuatro escenarios de HU-2.4 quedan en la clase esperada, la consulta de un usuario fuera del framework se detecta en menos de 2 minutos y se sabe cómo atribuir las consultas internas de un procedimiento a su batch.
- Ítem 3: los seis casos se comportan como indica la sección 5 y el CALL de huellas queda trazado por el clasificador del Ítem 2.
- Hay un informe corto de decisiones por ítem, listo para hablar con los demás equipos.

## 9. Preguntas abiertas

- ¿Qué campos entrega hoy la POC de Arquitectura y qué le falta para atribuir a batch y suscriptor?
- ¿La facturación se cuadra por registros entregados o por personas únicas consultadas?
- ¿Qué debe pasar con una consulta de clase B: solo registrarla, alertar o bloquearla con permisos? ¿Quién la revisa y en cuánto tiempo?
- ¿Cuál es la regla exacta de "válido" y en qué paso del batch se determina?
- ¿Cuál es la interfaz del flujo actual de huellas y quién es su dueño?
- Si no hay personas válidas, ¿se genera una huella vacía, se omite o se notifica?
- Solo si se evalúa zero-ETL de DynamoDB a Redshift después de la PoC: ¿el clúster ALPHA es RA3? (requiere también point-in-time recovery y case sensitivity, y debería excluir el `taskToken`).
