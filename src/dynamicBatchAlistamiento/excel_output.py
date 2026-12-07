"""
Conversion de las salidas OUT1/OUT2/OUT99 (y OUT3) de un producto a un unico .xlsx.

Modulo de apoyo de ``alistamiento.py`` (se despliega con ``--extra-py-files`` junto a los
wheels de ``reconocer_excel`` y ``openpyxl``, que solo se importan al convertir). No lee
argumentos del job ni toca AWS Glue al importarse, por lo que se puede probar en local.
Con ``.OUT3`` el libro lleva la hoja "Estadisticas" como primera hoja.
"""

import os
import shutil
import tempfile
from typing import Any, Callable, Dict, Optional

from plan_excel import SALIDA_ESTADISTICAS, SALIDAS, ErrorConfiguracionExcel, PlanExcel


def _validar_claves(plan: PlanExcel, claves_csv: Dict[str, Optional[str]]) -> None:
    if all(claves_csv.get(salida) is None for salida in SALIDAS):
        raise ErrorConfiguracionExcel(
            "Ninguna de las carpetas %s de %s tiene archivos; no se genera el Excel"
            % (", ".join(SALIDAS), plan.codigo_producto)
        )
    if SALIDA_ESTADISTICAS in plan.carpetas and claves_csv.get(SALIDA_ESTADISTICAS) is None:
        raise ErrorConfiguracionExcel(
            "La carpeta %s (estadisticas) de %s no tiene archivos; el SP de estadisticas debe dejar al "
            "menos el encabezado" % (SALIDA_ESTADISTICAS, plan.codigo_producto)
        )


def _descargar(s3: Any, bucket: str, clave: str, trabajo: str, salida: str) -> str:
    local = os.path.join(trabajo, salida + ".csv")
    print("Descargando s3://%s/%s" % (bucket, clave))
    s3.download_file(bucket, clave, local)
    return local


def _descargar_salidas(s3: Any, bucket: str, claves_csv: Dict[str, Optional[str]], trabajo: str):
    rutas: Dict[str, Optional[str]] = {}
    for salida in SALIDAS:
        clave = claves_csv.get(salida)
        if clave is None:
            print("WARNING: %s sin archivos; la hoja saldra solo con encabezados" % salida)
            rutas[salida] = None
        else:
            rutas[salida] = _descargar(s3, bucket, clave, trabajo, salida)
    return rutas


def generar_excel(
    s3: Any,
    bucket: str,
    plan: PlanExcel,
    claves_csv: Dict[str, Optional[str]],
    clave_salida: str,
    convertidor: Optional[Callable[..., Any]] = None,
    directorio_trabajo: Optional[str] = None,
) -> str:
    """Descarga los CSV concatenados, genera el .xlsx y lo sube a ``clave_salida``.

    :param claves_csv: ``{"OUT1": clave|None, "OUT2": ..., "OUT99": ...}`` (y ``"OUT3"`` si el
        plan lo trae); ``None`` indica que la carpeta no tenia archivos (la hoja sale solo con
        encabezados; para OUT3 es un error porque las estadisticas no tienen hoja vacia).
    :param convertidor: reemplazo de ``reconocer_excel.salidas_producto.convertir_salidas``
        (para pruebas).
    :returns: la clave del .xlsx publicado.
    """
    _validar_claves(plan, claves_csv)
    if convertidor is None:
        from reconocer_excel.salidas_producto import convertir_salidas as convertidor

    trabajo = tempfile.mkdtemp(prefix="excel_output_", dir=directorio_trabajo)
    try:
        rutas = _descargar_salidas(s3, bucket, claves_csv, trabajo)
        argumentos_extra = {}
        if SALIDA_ESTADISTICAS in plan.carpetas:
            argumentos_extra["csv_out3"] = _descargar(
                s3, bucket, claves_csv[SALIDA_ESTADISTICAS], trabajo, SALIDA_ESTADISTICAS
            )
        destino = os.path.join(trabajo, "salida")
        os.makedirs(destino)
        resultado = convertidor(
            plan.codigo_producto, rutas["OUT1"], rutas["OUT2"], rutas["OUT99"], destino,
            plan.nombre_xlsx, directorio_temporal=trabajo, **argumentos_extra,
        )
        print("Subiendo s3://%s/%s (hojas: %s)" % (bucket, clave_salida, getattr(resultado, "hojas", "")))
        s3.upload_file(str(resultado.archivo), bucket, clave_salida)
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
    return clave_salida
