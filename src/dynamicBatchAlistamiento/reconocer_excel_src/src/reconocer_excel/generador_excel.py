"""Escritura del libro Excel con openpyxl en modo write-only.

Reemplaza la exportación JasperReports (plantillas ``InformeExcel.jrxml``,
``ConDatos.jrxml`` y ``ConDatosInconcistencias.jrxml``) reproduciendo el formato
de las hojas de datos del libro de ejemplo ``Reconocer_Esencial-ConOrigen.xlsx``.

Se usa ``openpyxl.Workbook(write_only=True)``: cada hoja se escribe fila a fila
en un XML temporal, de modo que el consumo de memoria no depende del tamaño de
los CSV. Las filas deben escribirse en orden y el .xlsx se arma (una sola vez)
al cerrar el libro.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set

from openpyxl import Workbook
from openpyxl.cell import Cell, WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import Color
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError

from . import constantes as C
from .esquema import Columna, Esquema

LOG = logging.getLogger(__name__)

_CARACTERES_HOJA_INVALIDOS = re.compile(r"[\[\]:*?/\\]")
_ENTERO = re.compile(r"^-?(0|[1-9]\d{0,14})$")
_DECIMAL = re.compile(r"^-?(0|[1-9]\d{0,14})\.\d{1,10}$")


def _argb(color: str) -> str:
    """``#RRGGBB`` -> ``FFRRGGBB`` (formato de color de openpyxl)."""
    return "FF" + color.lstrip("#").upper()


def _texto_seguro(texto: str) -> str:
    return ILLEGAL_CHARACTERS_RE.sub(" ", texto)[: C.MAX_LARGO_CELDA]


class GeneradorExcel:
    """Construye el libro de salida hoja por hoja."""

    def __init__(self, ruta_salida: Path, detectar_tipos: bool = False,
                 directorio_temporal: Optional[str] = None) -> None:
        self.ruta_salida = Path(ruta_salida)
        self.detectar_tipos = detectar_tipos
        self.directorio_temporal = directorio_temporal
        self.libro = Workbook(write_only=True)
        self.libro.properties.title = "Reconocer"
        self.libro.properties.creator = "Experian"
        self._cerrado = False
        self._nombres_hoja: Set[str] = set()

        # Objetos de estilo compartidos por todas las celdas (openpyxl los
        # registra una sola vez en styles.xml).
        lado = Side(style="thin", color=Color(auto=True))
        self._borde = Border(left=lado, right=lado, top=lado, bottom=lado)
        self._alineacion_encabezado = Alignment(horizontal="center", vertical="center",
                                                wrap_text=True)
        self._alineacion_dato = Alignment(vertical="center")
        self._fuente_dato = Font(name=C.FUENTE_DATOS, size=10, family=2, color=Color(theme=1))
        self._fuente_subseccion = Font(name=C.FUENTE_ENCABEZADO, size=10, bold=True, family=2,
                                       color=_argb(C.COLOR_BLANCO))
        self._fuente_columnas = Font(name=C.FUENTE_ENCABEZADO, size=9, bold=True, family=2,
                                     color=_argb(C.COLOR_NEGRO))
        self._fuente_inconsistencias = Font(name=C.FUENTE_ENCABEZADO, size=9, bold=True,
                                            family=2, color=_argb(C.COLOR_BLANCO))
        self._rellenos: Dict[str, PatternFill] = {}

    # ------------------------------------------------------------------ util
    def _relleno(self, color: str) -> PatternFill:
        if color not in self._rellenos:
            self._rellenos[color] = PatternFill(fill_type="solid",
                                                fgColor=Color(rgb=_argb(color)),
                                                bgColor=Color(indexed=64))
        return self._rellenos[color]

    @contextlib.contextmanager
    def _directorio_temporal(self) -> Iterator[None]:
        """Dirige a ``directorio_temporal`` el XML temporal que openpyxl crea
        (con ``tempfile``) en el primer ``append`` de cada hoja."""
        if not self.directorio_temporal:
            yield
            return
        anterior = tempfile.tempdir
        tempfile.tempdir = self.directorio_temporal
        try:
            yield
        finally:
            tempfile.tempdir = anterior

    def _celda(self, hoja, valor: Optional[str], fuente: Font,
               relleno: Optional[PatternFill] = None,
               alineacion: Optional[Alignment] = None) -> Cell:
        celda = WriteOnlyCell(hoja)
        celda.font = fuente
        celda.border = self._borde
        if relleno is not None:
            celda.fill = relleno
        if alineacion is not None:
            celda.alignment = alineacion
        if valor is not None:
            celda.value = _texto_seguro(valor)
            # Siempre texto: openpyxl trataría "=..." como fórmula y "#N/A" como error.
            celda.data_type = "s"
        return celda

    def _celda_dato(self, hoja) -> Cell:
        return self._celda(hoja, None, self._fuente_dato, None, self._alineacion_dato)

    def _nombre_hoja_unico(self, nombre: str) -> str:
        base = _CARACTERES_HOJA_INVALIDOS.sub("", nombre).strip()[: C.MAX_LARGO_HOJA] or "Hoja"
        candidato, indice = base, 2
        while candidato.lower() in self._nombres_hoja:
            sufijo = f" ({indice})"
            candidato = base[: C.MAX_LARGO_HOJA - len(sufijo)] + sufijo
            indice += 1
        self._nombres_hoja.add(candidato.lower())
        return candidato

    @staticmethod
    def _color_subseccion(nombre: str, posicion: int) -> str:
        nombre = nombre.lower()
        for fragmento, color in C.COLORES_SUBSECCION:
            if fragmento in nombre:
                return color
        return C.PALETA_SUBSECCION_RESPALDO[posicion % len(C.PALETA_SUBSECCION_RESPALDO)]

    @staticmethod
    def _ancho_columna(columna: Columna) -> float:
        clave = columna.nombre.lower().strip()
        clave = re.sub(r"\s+\d+$", "", clave)
        if clave != "direccion":
            clave = re.sub(r"\s+(telefono|direccion)$", "", clave)
        clave = re.sub(r"\s+", " ", clave).strip()
        if clave in C.ANCHOS_COLUMNA:
            return C.ANCHOS_COLUMNA[clave]
        referencia = max(columna.longitud or 0, len(columna.nombre))
        return float(min(max(referencia, C.ANCHO_MINIMO), C.ANCHO_MAXIMO))

    def cerrar(self) -> None:
        """Guarda el libro. En write-only solo se puede guardar una vez.

        Se escribe en ``<destino>.parcial`` y se renombra al final, para no dejar
        un .xlsx incompleto si el guardado falla.
        """
        if self._cerrado:
            return
        self._cerrado = True
        parcial = self.ruta_salida.with_name(self.ruta_salida.name + ".parcial")
        try:
            self.libro.save(str(parcial))
            os.replace(str(parcial), str(self.ruta_salida))
        except BaseException:
            try:
                parcial.unlink()
            except OSError:
                pass
            raise

    def descartar(self) -> None:
        """Abandona el libro sin escribir el .xlsx y borra los XML temporales."""
        if self._cerrado:
            return
        self._cerrado = True
        for hoja in self.libro.worksheets:
            escritor = getattr(hoja, "_writer", None)
            if escritor is None:
                continue
            try:
                hoja.close()
            except Exception:  # noqa: BLE001 - solo se intenta liberar el archivo
                LOG.debug("No se pudo cerrar la hoja '%s'", hoja.title, exc_info=True)
            try:
                escritor.cleanup()
            except (OSError, ValueError):
                pass

    # ------------------------------------------------------- hojas de datos
    def agregar_hoja_datos(
        self,
        nombre: str,
        esquema: Esquema,
        filas: Iterable[List[str]],
        es_inconsistencia: bool = False,
        indices_columnas: Optional[List[int]] = None,
    ) -> int:
        """Escribe una hoja (o varias si se supera el límite de filas de Excel).

        :param indices_columnas: posiciones de las columnas del CSV a conservar
            (se usa para excluir columnas de inconsistencias). ``None`` = todas.
        :return: número de filas de datos escritas.
        """
        columnas = esquema.columnas
        filas_encabezado = 1 if es_inconsistencia else 2
        capacidad = C.MAX_FILAS_EXCEL - filas_encabezado

        hoja = self._crear_hoja_datos(nombre, esquema, es_inconsistencia)
        # Una celda con estilo por columna, reutilizada en cada fila: append()
        # serializa la fila completa antes de volver.
        celdas = [self._celda_dato(hoja) for _ in columnas]
        en_hoja, total, continuacion = 0, 0, 1
        for valores in filas:
            if indices_columnas is not None:
                valores = [valores[i] if i < len(valores) else "" for i in indices_columnas]
            if en_hoja >= capacidad:
                continuacion += 1
                LOG.warning("Hoja '%s' supera %d filas; se continúa en una hoja adicional",
                            nombre, capacidad)
                hoja = self._crear_hoja_datos(f"{nombre} ({continuacion})", esquema,
                                              es_inconsistencia)
                celdas = [self._celda_dato(hoja) for _ in columnas]
                en_hoja = 0
            self._escribir_fila_datos(hoja, celdas, valores, len(columnas))
            en_hoja += 1
            total += 1

        if total == 0:
            # Java (obtenerListaDatos) agrega una fila de espacios cuando no hay datos.
            self._escribir_fila_datos(hoja, celdas, [], len(columnas))
        LOG.info("Hoja '%s': %d filas de datos, %d columnas", nombre, total, len(columnas))
        return total

    def _crear_hoja_datos(self, nombre: str, esquema: Esquema, es_inconsistencia: bool):
        hoja = self.libro.create_sheet(self._nombre_hoja_unico(nombre))
        columnas = esquema.columnas
        # Anchos y altos deben fijarse antes del primer append.
        for indice, columna in enumerate(columnas):
            ancho = C.ANCHO_INCONSISTENCIAS if es_inconsistencia else self._ancho_columna(columna)
            hoja.column_dimensions[get_column_letter(indice + 1)].width = ancho

        filas: List[List[Cell]] = []
        if not es_inconsistencia:
            # Fila 1: subsecciones combinadas (DATOS DE IDENTIFICACION, TELEFONOS...).
            # En write-only se escriben todas las celdas del rango con el mismo
            # estilo para que relleno y bordes se vean en toda la combinación.
            hoja.row_dimensions[1].height = C.ALTO_FILA_SUBSECCION
            fila: List[Cell] = []
            inicio = 1
            for posicion, subseccion in enumerate(esquema.subsecciones):
                fin = inicio + len(subseccion.columnas) - 1
                relleno = self._relleno(self._color_subseccion(subseccion.nombre, posicion))
                fila.append(self._celda(hoja, subseccion.nombre.upper(), self._fuente_subseccion,
                                        relleno, self._alineacion_encabezado))
                for _ in range(inicio + 1, fin + 1):
                    fila.append(self._celda(hoja, None, self._fuente_subseccion, relleno,
                                            self._alineacion_encabezado))
                if fin > inicio:
                    hoja.merged_cells.add(f"{get_column_letter(inicio)}1:{get_column_letter(fin)}1")
                inicio = fin + 1
            filas.append(fila)

        # Fila de nombres de columna
        numero = len(filas) + 1
        if es_inconsistencia:
            fuente, relleno = self._fuente_inconsistencias, self._relleno(C.COLOR_AZUL_OSCURO)
            hoja.row_dimensions[numero].height = C.ALTO_FILA_COLUMNAS_INCONSISTENCIAS
        else:
            fuente, relleno = self._fuente_columnas, self._relleno(C.COLOR_GRIS_ENCABEZADO)
            hoja.row_dimensions[numero].height = C.ALTO_FILA_COLUMNAS
        filas.append([self._celda(hoja, columna.nombre, fuente, relleno,
                                  self._alineacion_encabezado) for columna in columnas])

        with self._directorio_temporal():
            hoja.append(filas[0])
        for fila in filas[1:]:
            hoja.append(fila)
        return hoja

    def _escribir_fila_datos(self, hoja, celdas: List[Cell], valores: List[str],
                             n_columnas: int) -> None:
        total = max(len(valores), n_columnas)
        while len(celdas) < total:
            celdas.append(self._celda_dato(hoja))
        for col in range(total):
            celda = celdas[col]
            valor = valores[col] if col < len(valores) else ""
            if valor == "":
                celda.value = None
                continue
            if self.detectar_tipos:
                if _ENTERO.match(valor):
                    celda.value = int(valor)
                    continue
                if _DECIMAL.match(valor):
                    celda.value = float(valor)
                    continue
            if len(valor) > C.MAX_LARGO_CELDA:
                valor = valor[: C.MAX_LARGO_CELDA]
            try:
                celda.value = valor
            except IllegalCharacterError:
                celda.value = ILLEGAL_CHARACTERS_RE.sub(" ", valor)
            # Siempre texto: openpyxl trataría "=..." como fórmula y "#N/A" como error.
            celda.data_type = "s"
        hoja.append(celdas if total == len(celdas) else celdas[:total])
