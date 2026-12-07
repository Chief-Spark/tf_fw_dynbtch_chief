"""
Decide si las salidas caben en las hojas del libro y como se llama cada hoja.

Si alguna salida tiene mas filas de las que caben en una hoja, no se genera el Excel: cada CSV
se entrega con el nombre de la hoja que le corresponderia. ``reconocer_excel`` solo se importa
al nombrar las hojas.
"""

import codecs
import csv
from typing import Any, Dict, Optional

from plan_excel import SALIDA_ESTADISTICAS, SALIDAS, PlanExcel

# Filas de encabezado de cada hoja de datos (subseccion + columnas; inconsistencias solo columnas).
FILAS_ENCABEZADO = {"OUT1": 2, "OUT2": 2, "OUT99": 1}
# Limite de filas de una hoja .xlsx (reconocer_excel.constantes.MAX_FILAS_EXCEL).
MAX_FILAS_EXCEL = 1_048_576


def contar_filas_csv(s3: Any, bucket: str, clave: str) -> int:
    """Filas de datos del CSV concatenado (sin el encabezado del UNLOAD), leyendolo en streaming."""
    cuerpo = s3.get_object(Bucket=bucket, Key=clave)["Body"]
    lector = csv.reader(codecs.getreader("utf-8")(cuerpo, errors="replace"), delimiter=";")
    filas = sum(1 for _ in lector)
    return max(filas - 1, 0)


def salidas_sobre_capacidad(s3: Any, bucket: str, claves_csv: Dict[str, Optional[str]]) -> Dict[str, int]:
    """``{"OUTn": filas}`` de las salidas cuyas filas no caben en una hoja del libro."""
    excedidas = {}
    for salida in SALIDAS:
        clave = claves_csv.get(salida)
        if clave is None:
            continue
        filas = contar_filas_csv(s3, bucket, clave)
        capacidad = MAX_FILAS_EXCEL - FILAS_ENCABEZADO[salida]
        print("%s: %d filas (capacidad de la hoja %d)" % (salida, filas, capacidad))
        if filas > capacidad:
            excedidas[salida] = filas
    return excedidas


def nombres_hojas(plan: PlanExcel) -> Dict[str, str]:
    """Nombre de la hoja del libro de cada ``OUTn`` del plan."""
    from reconocer_excel import constantes as C
    from reconocer_excel.hoja_estadisticas import NOMBRE_HOJA

    nombres = {
        "OUT1": C.CON_DATOS.nombre_hoja,
        "OUT2": C.SIN_DATOS.nombre_hoja,
        "OUT99": C.INCONSISTENCIAS.nombre_hoja,
        SALIDA_ESTADISTICAS: NOMBRE_HOJA,
    }
    return {salida: nombres[salida] for salida in plan.carpetas}
