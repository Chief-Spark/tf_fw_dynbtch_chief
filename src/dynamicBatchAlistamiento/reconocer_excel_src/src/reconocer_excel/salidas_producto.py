"""Libro Excel de un producto Reconocer a partir de sus tres salidas ``.OUTn``.

Cada producto deja en S3 tres CSV (``UNLOAD ... CSV HEADER``), uno por carpeta:

    ==========  ===============  =================================
    Carpeta     Tipo de archivo  Hoja
    ==========  ===============  =================================
    ``.OUT1``   CON_DATOS        Con datos ubicación
    ``.OUT2``   SIN_DATOS        Sin datos de ubicación
    ``.OUT99``  INCONSISTENCIA   Inconsistencias
    ==========  ===============  =================================

El CSV no trae subsecciones ni nombres visibles de columna: su primera línea son
los nombres de columna del ``SELECT`` (``tipo_id``, ``numero_id``...). Los
encabezados del Excel salen del ESQUEMA del producto, un JSON por producto
(``resources/esquemas/PP1001000006.json``) que genera
``Generacion_SPs/generador/exportar_esquemas.py`` desde los manifiestos y que
viaja dentro del wheel.

Esta función no toca S3: recibe archivos locales (los CSV ya concatenados) y deja
un ``.xlsx`` local. Descargar, subir, cifrar y borrar intermedios es de
``Output_merge``.

Antes de escribir el libro se comprueba que la primera línea de cada CSV coincida,
columna por columna, con los ``campo`` del ESQUEMA. Si no coincide el manifiesto y
el SQL desplegado están desalineados y el Excel saldría con los encabezados
corridos, así que se falla sin dejar ningún ``.xlsx``.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from . import constantes as C
from .conversor import (
    OpcionesConversion,
    ResultadoConversion,
    Solicitud,
    convertir_con_esquemas,
)
from .esquema import Columna, Esquema, Subseccion
from .estadisticas import construir_modelo, leer_csv as leer_csv_estadisticas
from .lector_csv import leer_encabezado

LOG = logging.getLogger(__name__)

VERSION_ESQUEMA = 1
SALIDAS: Tuple[str, ...] = ("OUT1", "OUT2", "OUT99")
TIPO_POR_SALIDA: Dict[str, str] = {
    "OUT1": C.CON_DATOS.clave,
    "OUT2": C.SIN_DATOS.clave,
    "OUT99": C.INCONSISTENCIAS.clave,
}

_PATRON_PRODUCTO = re.compile(r"^PP\d+$")
RutaArchivo = Union[str, Path]


class ErrorEsquemaProducto(ValueError):
    """El JSON de ESQUEMA del producto no existe o no es válido."""


class ErrorCsvSalida(ValueError):
    """Un CSV de salida no coincide con el ESQUEMA de su producto."""


@dataclass(frozen=True)
class EsquemaSalida:
    """ESQUEMA de una salida (``OUT1``, ``OUT2`` u ``OUT99``) de un producto."""

    salida: str
    tipo_archivo: str
    esquema: Esquema
    campos: Tuple[str, ...]  # nombres SQL: primera línea esperada del CSV


# ------------------------------------------------------------------ JSON
def _carpeta_esquemas():
    return resources.files(__package__) / "resources" / "esquemas"


def productos_disponibles() -> List[str]:
    """Códigos de producto con ESQUEMA empaquetado (``PP1001000001``...)."""
    return sorted(
        archivo.name[: -len(".json")]
        for archivo in _carpeta_esquemas().iterdir()
        if archivo.name.endswith(".json")
    )


def _error(codigo: Optional[str], mensaje: str) -> ErrorEsquemaProducto:
    return ErrorEsquemaProducto("ESQUEMA %s: %s" % (codigo or "?", mensaje))


def _construir_esquema(tipo_archivo: str, columnas: List[Dict[str, Any]]) -> Esquema:
    def columna(entrada: Dict[str, Any], subseccion: str) -> Columna:
        return Columna(
            nombre=entrada["nombre"],
            subseccion=subseccion,
            longitud=entrada.get("longitud"),
            campo=entrada["campo"],
        )

    if tipo_archivo == C.INCONSISTENCIAS.clave:
        # Una sola subsección sin título, igual que leer_esquema_inconsistencias.
        return Esquema([Subseccion(" ", [columna(c, " ") for c in columnas])])

    # Columnas consecutivas con la misma sección forman una subsección.
    subsecciones: List[Subseccion] = []
    actual: Optional[Subseccion] = None
    for entrada in columnas:
        seccion = entrada["seccion"]
        if actual is None or actual.nombre != seccion:
            actual = Subseccion(seccion)
            subsecciones.append(actual)
        actual.columnas.append(columna(entrada, seccion))
    return Esquema(subsecciones)


def esquemas_desde_documento(
    documento: Dict[str, Any], codigo_producto: Optional[str] = None
) -> Dict[str, EsquemaSalida]:
    """Valida el JSON de un producto y arma un ``EsquemaSalida`` por ``OUTn``."""
    codigo = documento.get("producto") if isinstance(documento, dict) else None
    if not isinstance(documento, dict):
        raise _error(codigo_producto, "el documento no es un objeto JSON")
    if documento.get("version") != VERSION_ESQUEMA:
        raise _error(codigo, "versión %r no soportada (se espera %d)"
                     % (documento.get("version"), VERSION_ESQUEMA))
    if codigo_producto is not None and codigo != codigo_producto:
        raise _error(codigo_producto, "el archivo declara el producto %r" % (codigo,))
    salidas = documento.get("salidas")
    if not isinstance(salidas, dict) or sorted(salidas) != sorted(SALIDAS):
        raise _error(codigo, "se esperaban las salidas %s y hay %s"
                     % (list(SALIDAS), sorted(salidas) if isinstance(salidas, dict) else salidas))

    resultado: Dict[str, EsquemaSalida] = {}
    for salida in SALIDAS:
        bloque = salidas[salida]
        tipo = bloque.get("tipo_archivo")
        if tipo != TIPO_POR_SALIDA[salida]:
            raise _error(codigo, "%s es %r y se esperaba %r" % (salida, tipo, TIPO_POR_SALIDA[salida]))
        columnas = bloque.get("columnas") or []
        if not columnas:
            raise _error(codigo, "%s no tiene columnas" % salida)
        if bloque.get("total_columnas") != len(columnas):
            raise _error(codigo, "%s: total_columnas=%r pero hay %d columnas"
                         % (salida, bloque.get("total_columnas"), len(columnas)))
        if [c.get("orden") for c in columnas] != list(range(1, len(columnas) + 1)):
            raise _error(codigo, "%s: el orden de las columnas no es consecutivo" % salida)
        for c in columnas:
            for clave in ("nombre", "campo") + (() if tipo == C.INCONSISTENCIAS.clave else ("seccion",)):
                if not isinstance(c.get(clave), str) or not c[clave].strip():
                    raise _error(codigo, "%s: la columna %r no tiene %r" % (salida, c.get("orden"), clave))
        campos = tuple(c["campo"] for c in columnas)
        if len({campo.lower() for campo in campos}) != len(campos):
            raise _error(codigo, "%s repite columnas" % salida)
        resultado[salida] = EsquemaSalida(salida, tipo, _construir_esquema(tipo, columnas), campos)
    return resultado


def cargar_esquemas_producto(codigo_producto: str) -> Dict[str, EsquemaSalida]:
    """Lee ``resources/esquemas/<codigo>.json`` y devuelve el ESQUEMA de cada ``OUTn``."""
    if not _PATRON_PRODUCTO.match(codigo_producto or ""):
        raise _error(codigo_producto, "código de producto inválido (se espera PP<dígitos>)")
    recurso = _carpeta_esquemas() / (codigo_producto + ".json")
    if not recurso.is_file():
        raise _error(codigo_producto, "no hay ESQUEMA empaquetado; disponibles: %s"
                     % ", ".join(productos_disponibles()))
    try:
        documento = json.loads(recurso.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise _error(codigo_producto, "JSON inválido: %s" % exc)
    return esquemas_desde_documento(documento, codigo_producto)


# -------------------------------------------------------------- validación
def validar_encabezado(
    salida: EsquemaSalida, ruta: Path, opciones: OpcionesConversion, codigo_producto: str = ""
) -> None:
    """La primera línea del CSV debe ser exactamente la lista de ``campo`` del ESQUEMA.

    Un archivo sin ninguna línea se acepta: es una salida sin filas.
    """
    encabezado = leer_encabezado(
        ruta, opciones.separador, opciones.codificacion, opciones.csv_entrecomillado
    )
    if encabezado is None:
        return
    esperado = salida.campos
    donde = "%s %s" % (codigo_producto, salida.salida)
    if len(encabezado) != len(esperado):
        raise ErrorCsvSalida(
            "%s: el CSV tiene %d columnas y el ESQUEMA %d" % (donde, len(encabezado), len(esperado))
        )
    for posicion, (real, previsto) in enumerate(zip(encabezado, esperado), start=1):
        if real.lower() != previsto.lower():
            raise ErrorCsvSalida(
                "%s: la columna %d del CSV es %r y el ESQUEMA espera %r"
                % (donde, posicion, real, previsto)
            )


# --------------------------------------------------------------- conversión
def convertir_salidas(
    codigo_producto: str,
    csv_out1: Optional[RutaArchivo],
    csv_out2: Optional[RutaArchivo],
    csv_out99: Optional[RutaArchivo],
    directorio_salida: RutaArchivo,
    nombre_salida: str,
    nombre_configuracion: str = "",
    opciones: Optional[OpcionesConversion] = None,
    directorio_temporal: Optional[RutaArchivo] = None,
    csv_out3: Optional[RutaArchivo] = None,
) -> ResultadoConversion:
    """Genera ``<directorio_salida>/<nombre_salida>`` con una hoja por salida.

    :param codigo_producto: ``PP1001000006``... (nombre del JSON de ESQUEMA).
    :param csv_out1: CSV concatenado de ``.OUT1`` (con datos), o ``None`` si no hay.
    :param csv_out2: CSV concatenado de ``.OUT2`` (sin datos), o ``None``.
    :param csv_out99: CSV concatenado de ``.OUT99`` (inconsistencias), o ``None``.
    :param nombre_salida: nombre final del libro, con extensión ``.xlsx``.
    :param nombre_configuracion: si contiene ``SARLAFT`` la hoja de con datos se
        llama "Salida SARLAFT" (igual que el conversor de archivos).
    :param directorio_temporal: dónde crear los temporales (por defecto el del sistema).
    :param csv_out3: CSV de ``.OUT3`` (estadísticas). Si se indica, el libro lleva la hoja
        "Estadísticas" como primera hoja; su encabezado debe ser
        ``seccion;orden;clave;etiqueta;cantidad`` y sus cifras deben cuadrar con las filas
        de las otras tres hojas (si no, ``ErrorEstadisticas`` y no se deja ningún .xlsx).
        Sin él, el libro sale con las tres hojas de siempre.

    Una salida ausente (``None``) o vacía deja su hoja con los encabezados y una fila
    vacía, como hace Java. Un CSV cuyos encabezados no coinciden con el ESQUEMA lanza
    ``ErrorCsvSalida`` y no deja ningún ``.xlsx``.
    """
    if not nombre_salida or Path(nombre_salida).name != nombre_salida \
            or not nombre_salida.lower().endswith("." + C.EXT_SALIDA):
        raise ValueError("nombre_salida debe ser un nombre de archivo .%s sin ruta: %r"
                         % (C.EXT_SALIDA, nombre_salida))

    esquemas = cargar_esquemas_producto(codigo_producto)

    base = opciones or OpcionesConversion()
    # El formato lo fija el UNLOAD (CSV con encabezado y campos entre comillas).
    opciones = dataclasses.replace(
        base,
        con_encabezado=True,
        csv_entrecomillado=True,
        nombre_configuracion=nombre_configuracion.strip() or base.nombre_configuracion,
    )

    trabajo = Path(tempfile.mkdtemp(
        prefix="salidas_producto_", dir=str(directorio_temporal) if directorio_temporal else None))
    try:
        if not opciones.directorio_temporal:
            temporal_openpyxl = trabajo / "openpyxl"
            temporal_openpyxl.mkdir()
            opciones = dataclasses.replace(opciones, directorio_temporal=str(temporal_openpyxl))

        entradas = {"OUT1": csv_out1, "OUT2": csv_out2, "OUT99": csv_out99}
        datos: Dict[Tuple[str, str], Path] = {}
        for salida in SALIDAS:
            origen = entradas[salida]
            if origen is None:
                ruta = trabajo / (salida + ".csv")
                ruta.write_bytes(b"")
                LOG.warning("%s %s: sin archivo; la hoja saldrá solo con encabezados",
                            codigo_producto, salida)
            else:
                ruta = Path(origen)
                if not ruta.is_file():
                    raise FileNotFoundError("No existe el CSV de %s: %s" % (salida, ruta))
                validar_encabezado(esquemas[salida], ruta, opciones, codigo_producto)
            datos[(esquemas[salida].tipo_archivo, "")] = ruta

        modelo = None
        if csv_out3 is not None:
            ruta_est = Path(csv_out3)
            if not ruta_est.is_file():
                raise FileNotFoundError("No existe el CSV de OUT3 (estadísticas): %s" % ruta_est)
            modelo = construir_modelo(codigo_producto, leer_csv_estadisticas(ruta_est))

        solicitud = Solicitud(id=codigo_producto, fecha="", datos=datos)
        resultados = convertir_con_esquemas(
            solicitud,
            {s.tipo_archivo: s.esquema for s in esquemas.values()},
            Path(directorio_salida),
            opciones,
            nombre_salida,
            estadisticas=modelo,
        )
        return resultados[0]
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
