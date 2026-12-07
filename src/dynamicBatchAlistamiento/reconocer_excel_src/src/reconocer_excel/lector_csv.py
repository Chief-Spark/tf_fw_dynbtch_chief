"""Lectura en streaming de los archivos planos (CSV y ESQUEMA).

Los CSV de salida de Teradata pueden ser muy grandes, por eso se leen línea a
línea y nunca se cargan completos en memoria.
"""
from __future__ import annotations

import codecs
import csv
import io
import logging
from pathlib import Path
from typing import Iterator, List, Optional, Union

LOG = logging.getLogger(__name__)

RutaArchivo = Union[str, Path]
_TAMANO_MUESTRA = 1024 * 1024


def detectar_codificacion(ruta: RutaArchivo, codificacion: str = "auto") -> str:
    """Devuelve la codificación a usar.

    Con ``auto`` intenta UTF-8 (con o sin BOM) sobre la primera MB del archivo y,
    si falla, usa ISO-8859-1 (codificación habitual de las salidas Teradata).
    """
    if codificacion and codificacion.lower() != "auto":
        return codificacion
    with open(ruta, "rb") as archivo:
        muestra = archivo.read(_TAMANO_MUESTRA)
    if muestra.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    decodificador = codecs.getincrementaldecoder("utf-8")()
    try:
        decodificador.decode(muestra, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        LOG.info("%s no es UTF-8; se lee como ISO-8859-1", ruta)
        return "latin-1"


def leer_lineas(ruta: RutaArchivo, codificacion: str = "auto") -> List[str]:
    """Lee un archivo pequeño (ESQUEMA) como lista de líneas."""
    cod = detectar_codificacion(ruta, codificacion)
    with io.open(ruta, "r", encoding=cod, errors="replace", newline="") as archivo:
        return [linea.rstrip("\r\n") for linea in archivo]


def limpiar_valor(valor: str) -> str:
    """Normaliza un valor: quita espacios externos y caracteres de control.

    Sustituye a ``CadenaUtil.arreglaDataColumna`` (librería util-experian, no
    incluida en este repositorio).
    """
    valor = valor.strip()
    if any(ord(c) < 32 for c in valor):
        valor = "".join(c if ord(c) >= 32 or c == "\t" else " " for c in valor)
    return valor


def _lector_csv(archivo, separador: str):
    """Lector CSV estándar: campos entre comillas dobles, ``""`` como comilla escapada."""
    return csv.reader(archivo, delimiter=separador, quotechar='"', doublequote=True)


def leer_encabezado(
    ruta: RutaArchivo,
    separador: str = ";",
    codificacion: str = "auto",
    entrecomillado: bool = False,
) -> Optional[List[str]]:
    """Campos de la primera línea (la que ``iterar_filas`` descarta como encabezado).

    Devuelve ``None`` si el archivo no tiene ninguna línea.
    """
    cod = detectar_codificacion(ruta, codificacion)
    with io.open(ruta, "r", encoding=cod, errors="replace", newline="") as archivo:
        if entrecomillado:
            campos = next(_lector_csv(archivo, separador), None)
        else:
            linea = next(iter(archivo), None)
            campos = None if linea is None else linea.rstrip("\r\n").split(separador)
    if campos is None:
        return None
    if campos and campos[0].startswith("\ufeff"):
        campos[0] = campos[0][1:]
    return [c.strip() for c in campos]


def _iterar_filas_entrecomilladas(
    ruta: RutaArchivo, separador: str, con_encabezado: bool, cod: str
) -> Iterator[List[str]]:
    with io.open(ruta, "r", encoding=cod, errors="replace", newline="") as archivo:
        primera = True
        for campos in _lector_csv(archivo, separador):
            if primera:
                primera = False
                if campos and campos[0].startswith("\ufeff"):
                    campos[0] = campos[0][1:]
                if con_encabezado:
                    continue
            if not any(c.strip() for c in campos):
                continue
            yield [limpiar_valor(v) for v in campos]


def iterar_filas(
    ruta: RutaArchivo,
    separador: str = ";",
    con_encabezado: bool = True,
    codificacion: str = "auto",
    entrecomillado: bool = False,
) -> Iterator[List[str]]:
    """Itera las filas de datos de un CSV separadas por ``separador``.

    - Si ``con_encabezado`` es verdadero se descarta la primera línea (igual que
      ``obtenerDatosArchivo(archivo, incluirEncabezados=true)`` en Java). Los
      nombres de las columnas siempre salen del ESQUEMA, no del encabezado CSV.
    - Las líneas vacías se omiten.
    - Con ``entrecomillado`` el archivo se lee como CSV estándar (campos entre
      comillas dobles, que pueden contener el separador, comillas o saltos de
      línea), que es lo que escribe ``UNLOAD ... CSV`` de Redshift. Sin él, cada
      línea se parte por el separador (salidas Teradata, sin comillas).
    """
    cod = detectar_codificacion(ruta, codificacion)
    if entrecomillado:
        yield from _iterar_filas_entrecomilladas(ruta, separador, con_encabezado, cod)
        return
    with io.open(ruta, "r", encoding=cod, errors="replace", newline="") as archivo:
        primera = True
        for linea in archivo:
            if primera:
                primera = False
                if linea.startswith("\ufeff"):
                    linea = linea[1:]
                if con_encabezado:
                    continue
            linea = linea.rstrip("\r\n")
            if not linea.strip():
                continue
            yield [limpiar_valor(v) for v in linea.split(separador)]
