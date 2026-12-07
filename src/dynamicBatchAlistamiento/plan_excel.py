"""
Validacion de las carpetas de salida de un producto con ``formato: xlsx`` y nombre del libro.

Modulo de apoyo de ``alistamiento.py``. No lee argumentos del job ni toca AWS al importarse.
Las carpetas son ``mergeTemp/<base>_<PPxxxxxxxxxx>.OUT1``, ``.OUT2`` y ``.OUT99``, y
opcionalmente ``.OUT3`` con las estadisticas.
"""

import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

EXTENSION_EXCEL = "xlsx"
SALIDAS = ("OUT1", "OUT2", "OUT99")
# Opcional: CSV de estadisticas (sp_<producto>_estadisticas). Con esta carpeta el libro lleva la hoja
# "Estadisticas" como primera hoja; sin ella sale con las tres hojas de siempre.
SALIDA_ESTADISTICAS = "OUT3"

# mergeTemp/<base>_<PPxxxxxxxxxx>.<OUTn>   (base = cliente+solicitud-facturacion-periodo)
_PATRON_CARPETA = re.compile(r"^(?P<base>.+)_(?P<codigo>PP\d+)\.(?P<salida>OUT1|OUT2|OUT3|OUT99)$")


class ErrorConfiguracionExcel(ValueError):
    """La configuracion de salidas o los archivos no permiten generar el Excel."""


@dataclass(frozen=True)
class PlanExcel:
    """Que carpetas alimentan el libro y como se llama el resultado."""

    codigo_producto: str
    nombre_xlsx: str
    carpetas: Dict[str, str]  # "OUT1" | "OUT2" | "OUT99" | "OUT3" -> folder_path


def es_modo_excel(folder_work: Iterable[Tuple[str, bool, Optional[str]]]) -> bool:
    """True si todas las carpetas piden ``xlsx``; error si solo algunas lo piden."""
    banderas = [str(ext or "").strip().lower() == EXTENSION_EXCEL for _, _, ext in folder_work]
    if banderas and all(banderas):
        return True
    if any(banderas):
        raise ErrorConfiguracionExcel(
            "formato 'xlsx' debe aplicarse a todas las carpetas de salidas o a ninguna"
        )
    return False


def _leer_carpeta(folder_path: str, headers: bool):
    nombre = folder_path.rstrip("/").rsplit("/", 1)[-1]
    coincide = _PATRON_CARPETA.match(nombre)
    if not coincide:
        raise ErrorConfiguracionExcel(
            "La carpeta '%s' no tiene la forma <base>_PPxxxxxxxxxx.OUT1|OUT2|OUT3|OUT99" % nombre
        )
    if not headers:
        raise ErrorConfiguracionExcel(
            "La carpeta '%s' debe tener cabeceras: true (el encabezado se valida contra el ESQUEMA)"
            % nombre
        )
    return coincide.group("salida"), coincide.group("base"), coincide.group("codigo")


def planear_excel(folder_work: Iterable[Tuple[str, bool, Optional[str]]]) -> PlanExcel:
    """Valida las carpetas (OUT1, OUT2 y OUT99 del mismo producto y lote) y nombra el libro."""
    carpetas: Dict[str, str] = {}
    bases, codigos = set(), set()
    for folder_path, headers, _ in folder_work:
        salida, base, codigo = _leer_carpeta(folder_path, headers)
        if salida in carpetas:
            raise ErrorConfiguracionExcel("La salida %s esta repetida en las carpetas" % salida)
        carpetas[salida] = folder_path
        bases.add(base)
        codigos.add(codigo)

    if set(carpetas) - {SALIDA_ESTADISTICAS} != set(SALIDAS):
        raise ErrorConfiguracionExcel(
            "El Excel requiere las carpetas %s (y opcionalmente %s); se recibieron %s"
            % (", ".join(SALIDAS), SALIDA_ESTADISTICAS, ", ".join(sorted(carpetas)) or "ninguna")
        )
    if len(bases) != 1 or len(codigos) != 1:
        raise ErrorConfiguracionExcel(
            "Las carpetas deben ser del mismo lote y producto (bases=%s, productos=%s)"
            % (sorted(bases), sorted(codigos))
        )
    codigo = codigos.pop()
    return PlanExcel(
        codigo_producto=codigo,
        nombre_xlsx="%s_%s.%s" % (bases.pop(), codigo, EXTENSION_EXCEL),
        carpetas=carpetas,
    )
