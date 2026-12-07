"""
Configuración del alistamiento Excel (`salidas.alistamiento`).

El alistamiento arma el entregable `.xlsx` a partir de las salidas ya unificadas. Lo ejecuta un
job de Glue PROPIO (no `output_merge`, que comparten todos los productos); el builder solo
decide si aplica, agrega el estado `AlistamientoGlueJob` después de `UnifyFilesGlueJob` y le
inyecta los argumentos.

Contrato en el YAML del producto (todo bajo `salidas`):

    salidas:
      aplica: true                  # el alistamiento exige que la unificación esté activa
      carpetas: [...]
      alistamiento:
        aplica: true                # opt-in; ausente o false => comportamiento actual
        plantilla: Plantillas/ReconocerMaster/Esencial.json   # llave del JSON de plantilla

Argumentos que recibe el job del Excel, además de los cinco de la unificación
(`--OUTPUT_BASE_PREFIX`, `--FOLDER_CONFIG`, `--TRIGGER_KEY`, `--NOMBRE_PRODUCTO`,
`--PAQUETE_ID`). Solo existen si `alistamiento.aplica` es true; si no, la máquina de estados
queda idéntica a la de siempre y el job de unificación no recibe ninguno de estos:

    --ENABLE_ALISTAMIENTO            "true"
    --ALISTAMIENTO_PLANTILLA         llave S3 del JSON de plantilla
    --ALISTAMIENTO_PLANTILLA_BUCKET  bucket de definiciones (donde viven el YAML y la plantilla)

    Identidad del lote: los MISMOS 6 valores que el framework le pasa a cada Stored Procedure
    (ver `render_stored_procedure`), para que el alistamiento y los SP hablen del mismo lote:

    --ALISTAMIENTO_EXECUTION_ID      id de ejecución (nombre del archivo)
    --ALISTAMIENTO_NIT               NIT del cliente (de mnemotecnicos.csv)
    --ALISTAMIENTO_FOLDER_PATH       carpeta del insumo
    --ALISTAMIENTO_CLIENT_ID         mnemotécnico del cliente (nombre del archivo)
    --ALISTAMIENTO_BILLING_ID        id de facturación (nombre del archivo)
    --ALISTAMIENTO_YEAR_MONTH        periodo (nombre del archivo)

Nota para el Glue: al ser un job propio, el Builder SIEMPRE le envía estos argumentos, así que
puede pedirlos como obligatorios en `getResolvedOptions`.
"""

from dataclasses import dataclass

from domain.exceptions import AlistamientoConfigError

# Parámetros que el framework le pasa a cada SP, y el argumento del Glue que lleva cada uno.
# Los nombres de la izquierda son los de `StepFunctionDefinitionBuilder.sp_parameters()`.
SP_PARAMETER_ARGUMENTS = {
    "execution_id": "--ALISTAMIENTO_EXECUTION_ID",
    "nit": "--ALISTAMIENTO_NIT",
    "folder_path": "--ALISTAMIENTO_FOLDER_PATH",
    "client_id": "--ALISTAMIENTO_CLIENT_ID",
    "billing_id": "--ALISTAMIENTO_BILLING_ID",
    "year_month": "--ALISTAMIENTO_YEAR_MONTH",
}


@dataclass(frozen=True)
class AlistamientoConfig:
    """Alistamiento resuelto y validado."""

    template_key: str

    def glue_arguments(self, template_bucket: str, sp_parameters: dict) -> dict:
        """
        Argumentos a inyectar en `glue:startJobRun.sync` (claves con prefijo `--`).

        Args:
            template_bucket: bucket de definiciones donde vive la plantilla.
            sp_parameters: los 6 parámetros que reciben los SP (claves de
                `SP_PARAMETER_ARGUMENTS`). Se exigen todos para no enviar un lote a medias.

        Raises:
            AlistamientoConfigError: falta alguno de los 6 parámetros.
        """
        missing = [key for key in SP_PARAMETER_ARGUMENTS if key not in sp_parameters]
        if missing:
            raise AlistamientoConfigError(
                f"Faltan parámetros del lote para el alistamiento: {missing}."
            )
        arguments = {
            "--ENABLE_ALISTAMIENTO": "true",
            "--ALISTAMIENTO_PLANTILLA": self.template_key,
            "--ALISTAMIENTO_PLANTILLA_BUCKET": template_bucket,
        }
        # Step Functions exige texto en los argumentos del Glue.
        for key, argument in SP_PARAMETER_ARGUMENTS.items():
            arguments[argument] = str(sp_parameters[key])
        return arguments


_ALLOWED_FIELDS = {"aplica", "plantilla"}


def resolve_alistamiento(output_config: dict) -> AlistamientoConfig | None:
    """
    Lee y valida `salidas.alistamiento`.

    Returns:
        AlistamientoConfig | None: None si el bloque no existe o `aplica` es false.

    Raises:
        AlistamientoConfigError: bloque mal formado (falla en el build, no en ejecución).
    """
    raw = output_config.get("alistamiento")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise AlistamientoConfigError("'salidas.alistamiento' debe ser un objeto (mapa).")

    unknown = set(raw) - _ALLOWED_FIELDS
    if unknown:
        raise AlistamientoConfigError(
            f"Campos desconocidos en 'salidas.alistamiento': {sorted(unknown)}. "
            f"Válidos: {sorted(_ALLOWED_FIELDS)}."
        )

    aplica = raw.get("aplica", False)
    # `"false"` (texto) es verdadero en Python: aceptar solo booleanos evita activarlo por error.
    if not isinstance(aplica, bool):
        raise AlistamientoConfigError(
            f"'salidas.alistamiento.aplica' debe ser true o false, se recibió {aplica!r}."
        )
    if not aplica:
        return None

    template = raw.get("plantilla")
    if not isinstance(template, str) or not template.strip():
        raise AlistamientoConfigError(
            "'salidas.alistamiento.plantilla' es obligatoria cuando aplica es true."
        )
    template = template.strip()
    if (
        template.startswith("/")
        or ".." in template.split("/")
        or not template.lower().endswith(".json")
    ):
        raise AlistamientoConfigError(
            "'salidas.alistamiento.plantilla' debe ser una llave relativa a un archivo .json "
            f"(sin '/' inicial ni '..'), se recibió {template!r}."
        )

    return AlistamientoConfig(template_key=template)
