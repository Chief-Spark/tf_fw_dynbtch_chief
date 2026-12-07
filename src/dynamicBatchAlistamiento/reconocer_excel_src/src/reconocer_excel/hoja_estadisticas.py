"""Escritura de la hoja "Estadísticas" (primera hoja del libro).

Reproduce la hoja del libro de ejemplo ``Reconocer_Ampliado.xlsx``: logos y título,
tabla de cantidades y porcentajes, siete gráficos y la tabla de Ayudas. Los
gráficos son nativos de Excel y leen sus datos de una hoja oculta
(``Datos gráficos``) que se escribe en la misma pasada y desde el mismo modelo que
la tabla, así que no se pueden descuadrar entre sí.

El libro se escribe con ``openpyxl`` en modo ``write_only``: las filas van en orden
y los estilos y anchos se fijan antes del primer ``append``.
"""
from __future__ import annotations

import math
import struct
from importlib import resources
from typing import Dict, List, Optional, Tuple

from openpyxl.cell import WriteOnlyCell
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.layout import Layout, ManualLayout
from openpyxl.chart.series import DataPoint
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.text import RichText, Text
from openpyxl.chart.title import Title
from openpyxl.chart.axis import ChartLines
from openpyxl.drawing.image import Image
from openpyxl.drawing.line import LineProperties
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties, RegularTextRun
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import Color
from openpyxl.utils import get_column_letter

from .estadisticas import Grafico, ModeloEstadisticas, cargar_ayudas

NOMBRE_HOJA = "Estadísticas"
NOMBRE_HOJA_DATOS = "Datos gráficos"

# Anchos de columna del libro de ejemplo (A..O)
ANCHOS = (0.82, 0.82, 25.82, 32.45, 5.0, 1.73, 3.27, 3.27, 13.27, 43.27, 1.73, 7.45, 26.73, 0.82, 28.27)
ULTIMA_COLUMNA = len(ANCHOS)
# Columnas (base 1, inclusive) de los tres bloques de gráficos
BLOQUES = ((3, 5), (7, 10), (12, 15))

ALTO_TITULO = 40
ALTO_BANDA = 60
ALTO_ENCABEZADO = 34
ALTO_FILA = 14
ALTO_FILA_DESTACADA = 16
ALTO_SEPARADOR = 15
ALTOS_GRAFICO = (158.15, 67.0)
ALTO_TITULO_AYUDAS = 21
ALTO_TITULO_GRUPO = 16
CARACTERES_POR_LINEA_AYUDA = 62
ALTO_LINEA_AYUDA = 13

ANCHO_GRAFICO_CM = 12.1  # lo que miden los bloques C:E, G:J y L:O
ALTO_GRAFICO_CM = 7.9    # las dos filas de cada grupo de gráficos (158,15 + 67 pt)

COLOR_BARRAS = "3680C2"
PALETA_TORTA = ("406EB3", "26478D", "982881", "5E2A7E", "C85997", "668BC2", "825193", "9DB3D9",
                "D9A3C9", "4F9A94")


class _ImagenPng(Image):
    """Imagen PNG sin Pillow: openpyxl exige Pillow para ``Image``; esta clase lee el
    tamaño del encabezado PNG y escribe los bytes del archivo tal cual."""

    def __init__(self, datos: bytes, ancho: int, alto: int) -> None:
        self.ref = None
        self._bytes = datos
        self.width, self.height = ancho, alto
        self.format = "png"

    def _data(self) -> bytes:
        return self._bytes


def _imagen(nombre: str, alto_px: int) -> _ImagenPng:
    datos = (resources.files(__package__) / "resources" / "imagenes" / nombre).read_bytes()
    if datos[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("%s no es un PNG" % nombre)
    ancho, alto = struct.unpack(">II", datos[16:24])
    return _ImagenPng(datos, int(round(ancho * alto_px / alto)), alto_px)


def _px(ancho_caracteres: float) -> int:
    return int(ancho_caracteres * 7 + 5)


# ------------------------------------------------------------------- estilos
class _Estilos:
    def __init__(self) -> None:
        def lado(color: str) -> Side:
            return Side(style="thin", color=Color(rgb="FF" + color))

        negro, blanco = lado("000000"), lado("FFFFFF")
        self.borde_negro = Border(left=negro, right=negro, top=negro, bottom=negro)
        self.borde_blanco = Border(left=blanco, right=blanco, top=blanco, bottom=blanco)
        self.borde_encabezado = Border(right=negro, bottom=negro)
        self.sin_borde = Border()
        self.izquierda = Alignment(horizontal="left", vertical="center", wrap_text=True)
        self.centro = Alignment(horizontal="center", vertical="center", wrap_text=True)
        self.fuente = Font(name="Arial", size=10, color="FF000000")
        self.fuente_blanca = Font(name="Arial", size=10, bold=True, color="FFFFFFFF")
        self.fuente_titulo = Font(name="Arial", size=18, bold=True, color="FF406EB3")
        self.fuente_ayudas = Font(name="Arial", size=14, bold=True, color="FF000000")
        self._rellenos: Dict[str, PatternFill] = {}

    def relleno(self, color: str) -> PatternFill:
        if color not in self._rellenos:
            self._rellenos[color] = PatternFill(fill_type="solid", fgColor=Color(rgb="FF" + color))
        return self._rellenos[color]

    def de_fila(self, estilo: str):
        """(fuente, relleno, borde, alineación) de una fila de la tabla."""
        if estilo in ("procesados", "inconsistencias"):
            return self.fuente_blanca, self.relleno("982881"), self.borde_negro, self.centro
        if estilo == "validos":
            return self.fuente_blanca, self.relleno("406EB3"), self.borde_negro, self.centro
        if estilo == "sin_datos":
            return self.fuente_blanca, self.relleno("668BC2"), self.borde_blanco, self.izquierda
        if estilo == "con_datos":
            return self.fuente_blanca, self.relleno("668BC2"), self.borde_negro, self.izquierda
        return self.fuente, self.relleno("FFFFFF"), self.borde_negro, self.izquierda


class _Rejilla:
    """Celdas de la hoja por (fila, columna); al final se vuelcan en orden con ``append``."""

    def __init__(self, hoja, estilos: _Estilos) -> None:
        self.hoja = hoja
        self.estilos = estilos
        self.celdas: Dict[int, Dict[int, WriteOnlyCell]] = {}
        self.alturas: Dict[int, float] = {}
        self.fusiones: List[str] = []

    def poner(self, fila: int, columna: int, valor, fuente, relleno, borde, alineacion,
              formato: Optional[str] = None) -> None:
        celda = WriteOnlyCell(self.hoja)
        celda.font, celda.fill, celda.border, celda.alignment = fuente, relleno, borde, alineacion
        if valor is not None:
            celda.value = valor
            if isinstance(valor, str):
                celda.data_type = "s"
        if formato:
            celda.number_format = formato
        self.celdas.setdefault(fila, {})[columna] = celda

    def rango(self, fila: int, desde: int, hasta: int, valor, fuente, relleno, borde, alineacion,
              formato: Optional[str] = None, filas: int = 1) -> None:
        """Rango combinado con el mismo estilo en todas sus celdas (para que se vean los bordes)."""
        for f in range(fila, fila + filas):
            for c in range(desde, hasta + 1):
                self.poner(f, c, valor if (f == fila and c == desde) else None,
                           fuente, relleno, borde, alineacion, formato)
        if hasta > desde or filas > 1:
            self.fusiones.append("%s%d:%s%d" % (get_column_letter(desde), fila,
                                                get_column_letter(hasta), fila + filas - 1))

    @property
    def ultima_fila(self) -> int:
        return max(max(self.celdas), max(self.alturas))

    def volcar(self, directorio_temporal) -> None:
        hoja = self.hoja
        for indice, ancho in enumerate(ANCHOS, start=1):
            hoja.column_dimensions[get_column_letter(indice)].width = ancho
        for fila, alto in self.alturas.items():
            hoja.row_dimensions[fila].height = alto
        for rango in self.fusiones:
            hoja.merged_cells.add(rango)
        for fila in range(1, self.ultima_fila + 1):
            por_columna = self.celdas.get(fila, {})
            valores = [por_columna.get(c) for c in range(1, ULTIMA_COLUMNA + 1)]
            if fila == 1:
                with directorio_temporal():
                    hoja.append(valores)
            else:
                hoja.append(valores)


# ------------------------------------------------------------------- gráficos
def _texto_titulo(texto: str) -> Title:
    propiedades = CharacterProperties(sz=1100, b=True, solidFill="000000")
    parrafo = Paragraph(pPr=ParagraphProperties(defRPr=propiedades), endParaRPr=propiedades,
                        r=[RegularTextRun(rPr=propiedades, t=texto)])
    return Title(tx=Text(rich=RichText(p=[parrafo])), overlay=False)


def _crear_grafico(grafico: Grafico, datos, primera: int, ultima: int):
    """``primera``/``ultima``: filas de datos en la hoja oculta; el encabezado está en ``primera - 1``."""
    valores = Reference(datos, min_col=2, min_row=primera - 1, max_row=ultima)
    categorias = Reference(datos, min_col=1, min_row=primera, max_row=ultima)
    if grafico.tipo == "torta":
        chart = PieChart()
        chart.add_data(valores, titles_from_data=True)
        chart.set_categories(categorias)
        chart.legend = None
        chart.firstSliceAng = grafico.angulo_inicial
        serie = chart.series[0]
        for indice in range(len(grafico.categorias)):
            punto = DataPoint(idx=indice)
            punto.graphicalProperties = GraphicalProperties(
                solidFill=PALETA_TORTA[indice % len(PALETA_TORTA)], ln=LineProperties(solidFill="FFFFFF"))
            serie.dPt.append(punto)
        etiquetas = DataLabelList()
        etiquetas.showCatName, etiquetas.showPercent = True, True
        etiquetas.showVal = etiquetas.showSerName = etiquetas.showLegendKey = False
        etiquetas.showLeaderLines = True
        etiquetas.separator = " "
        etiquetas.position = "outEnd"
        etiquetas.txPr = RichText(p=[Paragraph(pPr=ParagraphProperties(
            defRPr=CharacterProperties(sz=800, b=True)), endParaRPr=CharacterProperties(sz=800))])
        serie.dLbls = etiquetas
        chart.plot_area.layout = Layout(manualLayout=ManualLayout(
            layoutTarget="inner", x=0.33, y=0.28, w=0.34, h=0.56, xMode="edge", yMode="edge"))
    else:
        chart = BarChart()
        chart.type = "bar"
        chart.varyColors = False  # una sola serie "Valor" en la leyenda, no una entrada por categoría
        chart.gapWidth = 40
        chart.x_axis.tickLblSkip = 1  # mostrar todas las categorías
        chart.add_data(valores, titles_from_data=True)
        chart.set_categories(categorias)
        chart.x_axis.scaling.orientation = "maxMin"  # primera categoría arriba
        chart.x_axis.delete = False
        chart.y_axis.delete = False
        chart.y_axis.number_format = "#,##0"
        chart.y_axis.majorGridlines = ChartLines(spPr=GraphicalProperties(
            ln=LineProperties(prstDash="dash", solidFill="BFBFBF")))
        chart.x_axis.txPr = RichText(p=[Paragraph(pPr=ParagraphProperties(
            defRPr=CharacterProperties(sz=800, b=True)), endParaRPr=CharacterProperties(sz=800))])
        chart.legend.position = "b"
        chart.legend.overlay = False
        serie = chart.series[0]
        serie.graphicalProperties = GraphicalProperties(
            solidFill=COLOR_BARRAS, ln=LineProperties(solidFill=COLOR_BARRAS))
    chart.title = _texto_titulo(grafico.titulo)
    chart.width, chart.height = ANCHO_GRAFICO_CM, ALTO_GRAFICO_CM
    chart.roundedCorners = False
    # El marco lo pone el propio gráfico: el lienzo tapa los bordes de las celdas que ocupa.
    chart.graphical_properties = GraphicalProperties(ln=LineProperties(solidFill="000000", w=9525))
    return chart


def _escribir_datos_graficos(hoja, graficos: List[Grafico], directorio_temporal) -> Dict[str, Tuple[int, int]]:
    """Hoja oculta con una tabla (categoría, valor) por gráfico. Devuelve las filas de datos de cada uno."""
    hoja.sheet_state = "hidden"
    hoja.column_dimensions["A"].width = 45
    hoja.column_dimensions["B"].width = 14
    filas: Dict[str, Tuple[int, int]] = {}
    actual = 0  # última fila escrita
    for grafico in graficos:
        n = len(grafico.categorias)
        filas[grafico.id] = (actual + 2, actual + 1 + n)  # el encabezado va en actual + 1
        registros = ([[grafico.titulo, "Valor"]] + [[c, v] for c, v in zip(grafico.categorias, grafico.valores)]
                     + [[None, None]])
        for registro in registros:
            if actual == 0:
                with directorio_temporal():
                    hoja.append(registro)
            else:
                hoja.append(registro)
            actual += 1
    return filas


# ---------------------------------------------------------------------- hoja
def escribir_hoja_estadisticas(generador, modelo: ModeloEstadisticas) -> None:
    """Crea la hoja "Estadísticas" (y la hoja oculta de datos de gráficos) en el libro del generador."""
    libro = generador.libro
    hoja = libro.create_sheet(generador._nombre_hoja_unico(NOMBRE_HOJA))
    hoja.sheet_view.showGridLines = False
    estilos = _Estilos()
    rejilla = _Rejilla(hoja, estilos)
    blanco = estilos.relleno("FFFFFF")

    # Fila 1: título (los logos se añaden como imágenes)
    rejilla.alturas[1] = ALTO_TITULO
    rejilla.rango(1, 4, 12, modelo.titulo, estilos.fuente_titulo, blanco, estilos.sin_borde, estilos.centro)
    rejilla.alturas[2] = ALTO_BANDA

    # Fila 3: encabezados
    rejilla.alturas[3] = ALTO_ENCABEZADO
    rejilla.rango(3, 1, 4, None, estilos.fuente, blanco, estilos.borde_encabezado, estilos.izquierda)
    azul = estilos.relleno("406EB3")
    rejilla.rango(3, 5, 8, modelo.encabezado_cantidad, estilos.fuente_blanca, azul, estilos.borde_negro,
                  estilos.centro)
    rejilla.poner(3, 9, modelo.encabezado_porcentaje, estilos.fuente_blanca, azul, estilos.borde_negro,
                  estilos.centro)

    # Tabla
    fila = 3
    for dato in modelo.filas:
        fila += 1
        fuente, relleno, borde, alineacion = estilos.de_fila(dato.estilo)
        rejilla.alturas[fila] = ALTO_FILA if dato.estilo == "normal" else ALTO_FILA_DESTACADA
        rejilla.rango(fila, 1, 4, dato.etiqueta, fuente, relleno, borde, alineacion)
        rejilla.rango(fila, 5, 8, dato.cantidad, fuente, relleno, borde, alineacion, "#,##0")
        rejilla.poner(fila, 9, dato.porcentaje, fuente, relleno, borde, alineacion, "0.00%")
    fin_tabla = fila

    # Gráficos: marcos combinados (tres bloques por fila) y posición de cada gráfico
    anclas: List[Tuple[Grafico, str]] = []
    fila = fin_tabla
    if modelo.graficos:
        grupos = max(g.ubicacion[0] for g in modelo.graficos) + 1
        rejilla.alturas[fin_tabla + 1] = ALTO_SEPARADOR
        for grupo in range(grupos):
            primera = fin_tabla + 2 + 3 * grupo
            rejilla.alturas[primera], rejilla.alturas[primera + 1] = ALTOS_GRAFICO
            if grupo < grupos - 1:
                rejilla.alturas[primera + 2] = ALTO_SEPARADOR
        for grafico in modelo.graficos:
            grupo, bloque = grafico.ubicacion
            primera = fin_tabla + 2 + 3 * grupo
            desde, hasta = BLOQUES[bloque]
            rejilla.rango(primera, desde, hasta, None, estilos.fuente, blanco, estilos.sin_borde,
                          estilos.izquierda, filas=2)
            anclas.append((grafico, "%s%d" % (get_column_letter(desde), primera)))
        fila = fin_tabla + 2 + 3 * (grupos - 1) + 1
    else:
        fila = fin_tabla + 1
        rejilla.alturas[fila] = ALTO_SEPARADOR

    # Ayudas
    ayudas = cargar_ayudas()
    fila += 1
    rejilla.alturas[fila] = ALTO_TITULO_AYUDAS
    rejilla.rango(fila, 1, 4, ayudas["titulo"], estilos.fuente_ayudas, blanco, estilos.borde_blanco,
                  estilos.centro)
    fila += 1
    rejilla.alturas[fila] = 12
    for grupo in ayudas["grupos"]:
        fila += 1
        rejilla.alturas[fila] = ALTO_TITULO_GRUPO
        rejilla.rango(fila, 1, 4, grupo["titulo"], estilos.fuente_blanca, azul, estilos.borde_negro,
                      estilos.izquierda)
        for linea in grupo["lineas"]:
            fila += 1
            renglones = max(1, math.ceil(len(linea) / CARACTERES_POR_LINEA_AYUDA))
            rejilla.alturas[fila] = max(12, ALTO_LINEA_AYUDA * renglones)
            rejilla.rango(fila, 1, 4, linea, estilos.fuente, blanco, estilos.borde_negro, estilos.izquierda)

    # Hoja oculta con los datos de los gráficos (antes de volcar: las referencias usan su nombre)
    hoja_datos = None
    filas_datos: Dict[str, Tuple[int, int]] = {}
    if modelo.graficos:
        hoja_datos = libro.create_sheet(generador._nombre_hoja_unico(NOMBRE_HOJA_DATOS))
        filas_datos = _escribir_datos_graficos(hoja_datos, modelo.graficos, generador._directorio_temporal)

    # Logos y gráficos
    hoja.add_image(_imagen("logo_datacredito_experian.png", 50), "B1")
    hoja.add_image(_imagen("iconos_contacto.png", 50), "M1")
    for grafico, ancla in anclas:
        primera, ultima = filas_datos[grafico.id]
        hoja.add_chart(_crear_grafico(grafico, hoja_datos, primera, ultima), ancla)

    rejilla.volcar(generador._directorio_temporal)
