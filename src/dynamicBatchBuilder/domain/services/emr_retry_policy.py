"""
Política de reintentos y timeout de los pasos EMR Serverless.

Un paso `tipo: emr` puede declarar en el YAML (todo opcional):

    reintentos:
      max_reintentos: 3          # reintentos DESPUÉS del intento original (0 = sin reintentos)
      intervalo_segundos: 60     # espera antes del primer reintento
      backoff: 2.0               # multiplicador de la espera en cada reintento
    timeout_segundos: 7200       # tope de duración de CADA intento del job

Con `max_reintentos: 3` el job se ejecuta como máximo 4 veces (1 original + 3 reintentos).

Diseño: los reintentos se modelan como un bucle explícito en la rama de la Step Function
(Catch -> ExecutionRecord -> ErrorCheck -> Wait -> mismo Task) y NO con el campo `Retry`
nativo de ASL. Motivo: el `ExecutionRecord` ya existente escribe en DynamoDB cada intento
fallido, de modo que Operaciones ve "intento 2 de 4" en la tabla de eventos. Con `Retry`
nativo los intentos intermedios no dejan rastro en DynamoDB.

Clasificación de errores: se reintenta todo error del paso EMR (fallas transitorias de
capacidad/throttling/timeouts y fallas del job), EXCEPTO los de configuración o permisos,
que fallan igual en cada intento (ver NON_RETRIABLE_ERROR_MARKERS).
"""

from dataclasses import dataclass

from domain.services.emr_target_resolver import EMRTargetError

DEFAULT_MAX_RETRIES = 3
DEFAULT_INTERVAL_SECONDS = 60
DEFAULT_BACKOFF_RATE = 2.0
# Tope por intento. Sin tope, un job colgado bloquea la corrida y los reintentos lo multiplican.
DEFAULT_TIMEOUT_SECONDS = 7200

# Variable de estado (scope de la rama) con los intentos fallidos acumulados. El paso previo
# al Nivel 1 usa otro nombre (PRE_ATTEMPT_VAR) para no compartir nombre con las ramas de los
# niveles, que viven en un scope interno del mismo estado.
ATTEMPT_VAR = "emrAttempt"
PRE_ATTEMPT_VAR = "emrPreAttempt"

MAX_RETRIES_LIMIT = 10
# Tope de la espera entre intentos para que un backoff alto no deje la corrida dormida horas.
MAX_WAIT_SECONDS = 900

# Fragmentos (sensibles a mayúsculas) del `Error`/`Cause` que indican un fallo determinista:
# reintentar solo suma costo y tiempo. Cualquier otro error se considera reintentable.
#
# OJO: los nombres exactos de error de la integración optimizada emr-serverless no están
# documentados por AWS; por eso se clasifica por fragmento y no por nombre exacto. Verificar
# contra un fallo real en develop (ver docs/componentes/definiciones/emr-serverless.md).
#
# Verificado en develop (26-oct-2026): el AssumeRole cross-account fallido NO trae "AccessDenied"
# sino "is not authorized to assume the task state's role"; sin el marcador "is not authorized"
# se reintentó 3 veces (60+120+240 s = 7 min) un error que nunca se arregla solo.
NON_RETRIABLE_ERROR_MARKERS = (
    "AccessDenied",
    "is not authorized",
    "ValidationException",
    "ResourceNotFoundException",
    "States.Permissions",
    "States.Runtime",
    "States.QueryEvaluationError",
)


class EMRRetryConfigError(EMRTargetError):
    """Configuración inválida de `reintentos` / `timeout_segundos` en un paso EMR."""


@dataclass(frozen=True)
class EmrRetryPolicy:
    """Política resuelta de un paso EMR."""

    max_retries: int = DEFAULT_MAX_RETRIES
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    backoff_rate: float = DEFAULT_BACKOFF_RATE
    timeout_seconds: int | None = DEFAULT_TIMEOUT_SECONDS

    @property
    def retries_enabled(self) -> bool:
        return self.max_retries > 0

    @property
    def max_attempts(self) -> int:
        """Ejecuciones totales posibles: intento original + reintentos."""
        return self.max_retries + 1


def _as_int(value, field: str, minimum: int, maximum: int | None = None) -> int:
    # bool es subclase de int: `true` en el YAML no es un entero válido aquí.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise EMRRetryConfigError(f"'{field}' debe ser un entero, se recibió {value!r}.")
    number = int(value)
    if number < minimum or (maximum is not None and number > maximum):
        rango = f">= {minimum}" if maximum is None else f"entre {minimum} y {maximum}"
        raise EMRRetryConfigError(f"'{field}' debe ser {rango}, se recibió {number}.")
    return number


def resolve_retry_policy(proc: dict) -> EmrRetryPolicy:
    """
    Resuelve la política de un procedimiento `tipo: emr` aplicando defaults.

    Args:
        proc (dict): procedimiento del YAML.

    Raises:
        EMRRetryConfigError: si algún valor es inválido (falla en build, no en ejecución).
    """
    raw = proc.get("reintentos")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise EMRRetryConfigError("'reintentos' debe ser un objeto (mapa).")

    unknown = set(raw) - {"max_reintentos", "intervalo_segundos", "backoff"}
    if unknown:
        raise EMRRetryConfigError(
            f"Campos desconocidos en 'reintentos': {sorted(unknown)}. "
            "Válidos: max_reintentos, intervalo_segundos, backoff."
        )

    max_retries = _as_int(
        raw.get("max_reintentos", DEFAULT_MAX_RETRIES),
        "reintentos.max_reintentos", 0, MAX_RETRIES_LIMIT,
    )
    interval = _as_int(
        raw.get("intervalo_segundos", DEFAULT_INTERVAL_SECONDS),
        "reintentos.intervalo_segundos", 1,
    )

    backoff = raw.get("backoff", DEFAULT_BACKOFF_RATE)
    if isinstance(backoff, bool) or not isinstance(backoff, (int, float)) or backoff < 1:
        raise EMRRetryConfigError(
            f"'reintentos.backoff' debe ser un número >= 1, se recibió {backoff!r}."
        )

    timeout = proc.get("timeout_segundos", DEFAULT_TIMEOUT_SECONDS)
    # `timeout_segundos: 0` desactiva el tope explícitamente.
    timeout_seconds = (
        None if timeout == 0 and not isinstance(timeout, bool)
        else _as_int(timeout, "timeout_segundos", 1)
    )

    return EmrRetryPolicy(
        max_retries=max_retries,
        interval_seconds=interval,
        backoff_rate=float(backoff),
        timeout_seconds=timeout_seconds,
    )


def jsonata_string_literal(value: str) -> str:
    """Literal de texto JSONata con comillas simples (escapa `\\` y `'`)."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def build_retry_condition(
    step_name: str, policy: EmrRetryPolicy, attempt_var: str = ATTEMPT_VAR
) -> str:
    """
    Condición JSONata del Choice que decide si se reintenta.

    `$<attempt_var>` = intentos fallidos acumulados (se incrementa en el Catch del Task).
    Se reintenta si: hay error, proviene del Task EMR (no de la escritura en DynamoDB),
    aún quedan reintentos y el error no es determinista.
    """
    markers = "|".join(m.replace(".", "\\.") for m in NON_RETRIABLE_ERROR_MARKERS)
    error_text = (
        "$string($states.input.error.Error) & ' ' & $string($states.input.error.Cause)"
    )
    return (
        "{% $exists($states.input.error) "
        f"and $states.input.failedStep = {jsonata_string_literal(step_name)} "
        f"and ${attempt_var} <= {policy.max_retries} "
        f"and $not($contains({error_text}, /{markers}/)) %}}"
    )


def build_wait_seconds_expression(
    policy: EmrRetryPolicy, attempt_var: str = ATTEMPT_VAR
) -> str:
    """Espera exponencial: intervalo * backoff^(fallos-1), redondeada y acotada."""
    return (
        f"{{% $min([{MAX_WAIT_SECONDS}, "
        f"$round({policy.interval_seconds} * $power({policy.backoff_rate}, ${attempt_var} - 1))]) %}}"
    )
