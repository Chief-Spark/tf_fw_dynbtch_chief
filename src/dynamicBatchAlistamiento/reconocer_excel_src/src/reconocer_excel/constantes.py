"""Constantes equivalentes a los enums Java del proyecto original.

- ``EnumNombreArchivoTeraData``  -> :data:`TIPOS_ARCHIVO`
- Constantes de ``AlistamientoServicio`` (nombres de pestañas, separador, etc.)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

# Separador por defecto (AlistamientoServicio.SEPARADOR_PARAMETRO)
SEPARADOR_DEFECTO = ";"
# Separador usado al construir nombres de archivo (AlistamientoServicio.SEP)
SEP_NOMBRE = "_"
EXT_DATOS = "CSV"
EXT_ESQUEMA = "ESQUEMA"
EXT_SALIDA = "xlsx"

# Prefijo del archivo de salida (EnumNombreArchivoTeraData.NOM_ARC_SALIDA)
PREFIJO_SALIDA = "Reconocer"

SUFIJO_PN = "PN"
SUFIJO_PJ = "PJ"

# Límite de filas de una hoja Excel (.xlsx)
MAX_FILAS_EXCEL = 1_048_576
# Longitud máxima de texto en una celda Excel
MAX_LARGO_CELDA = 32_767
# Longitud máxima de nombre de hoja
MAX_LARGO_HOJA = 31


@dataclass(frozen=True)
class TipoArchivo:
    """Equivalente a una entrada de ``EnumNombreArchivoTeraData``."""

    clave: str          # identificador interno
    codigo: str         # prefijo del nombre del archivo (ej. CON_DATOS)
    nombre_hoja: str    # nombre de la pestaña en Excel
    es_inconsistencia: bool = False


CON_DATOS = TipoArchivo("CON_DATOS", "CON_DATOS", "Con datos ubicación")
SIN_DATOS = TipoArchivo("SIN_DATOS", "SIN_DATOS", "Sin datos de ubicación")
CON_DATOS_CLIENTE = TipoArchivo(
    "CON_DATOS_PERSONALIZADO", "CON_DATOS_PERSONALIZADO", "Con datos ubicación cliente"
)
SIN_DATOS_CLIENTE = TipoArchivo(
    "SIN_DATOS_PERSONALIZADO", "SIN_DATOS_PERSONALIZADO", "Sin datos ubicación cliente"
)
INCONSISTENCIAS = TipoArchivo("INCONSISTENCIA", "INCONSISTENCIA", "Inconsistencias", True)

TIPOS_ARCHIVO: Tuple[TipoArchivo, ...] = (
    CON_DATOS,
    SIN_DATOS,
    CON_DATOS_CLIENTE,
    SIN_DATOS_CLIENTE,
    INCONSISTENCIAS,
)

# Para configuraciones SARLAFT la primera sección se llama distinto (SALIDA_SARLAFT)
NOMBRE_HOJA_SARLAFT = "Salida SARLAFT"

# Orden de las hojas.
#  - EJEMPLO: igual al libro de ejemplo Reconocer_Esencial-ConOrigen.xlsx
#  - JAVA:    igual a la plantilla Jasper InformeExcel.jrxml (inconsistencias primero)
ORDEN_HOJAS: Dict[str, Tuple[str, ...]] = {
    "EJEMPLO": (
        CON_DATOS.clave,
        SIN_DATOS.clave,
        CON_DATOS_CLIENTE.clave,
        SIN_DATOS_CLIENTE.clave,
        INCONSISTENCIAS.clave,
    ),
    "JAVA": (
        INCONSISTENCIAS.clave,
        CON_DATOS.clave,
        SIN_DATOS.clave,
        CON_DATOS_CLIENTE.clave,
        SIN_DATOS_CLIENTE.clave,
    ),
}

# Columnas del archivo de inconsistencias que el libro de ejemplo no muestra.
COLUMNAS_EXCLUIR_INCONSISTENCIAS_DEFECTO = ("ID_SOLICITUD", "ID_PLANTILLA")

# ---------------------------------------------------------------------------
# Estilos (tomados del libro de ejemplo y de las plantillas .jrxml)
# ---------------------------------------------------------------------------
COLOR_BLANCO = "#FFFFFF"
COLOR_NEGRO = "#000000"
COLOR_GRIS_ENCABEZADO = "#DDDDDD"
COLOR_AZUL = "#406EB3"
COLOR_AZUL_CLARO = "#668BC2"
COLOR_AZUL_OSCURO = "#26478D"
COLOR_MORADO = "#825193"
COLOR_MAGENTA = "#982881"
COLOR_ROSADO = "#C85997"

# Color de la fila de subsección según el nombre (comparación en minúsculas)
COLORES_SUBSECCION = (
    ("identificacion", COLOR_MORADO),
    ("telefono", COLOR_ROSADO),
    ("direccion", COLOR_AZUL),
    ("adicional", COLOR_AZUL_OSCURO),
)
PALETA_SUBSECCION_RESPALDO = (
    COLOR_MORADO,
    COLOR_ROSADO,
    COLOR_AZUL,
    COLOR_AZUL_OSCURO,
    COLOR_AZUL_CLARO,
    COLOR_MAGENTA,
)

FUENTE_ENCABEZADO = "Arial"
FUENTE_DATOS = "SansSerif"

ALTO_FILA_SUBSECCION = 42
ALTO_FILA_COLUMNAS = 36
ALTO_FILA_COLUMNAS_INCONSISTENCIAS = 36

# Anchos de columna del libro de ejemplo, por nombre "base" de la columna
# (sin el número de ocurrencia ni la palabra Telefono/Direccion).
ANCHOS_COLUMNA: Dict[str, float] = {
    "tipo id": 6.73,
    "numero id": 11.73,
    "primer apellido": 16.73,
    "segundo apellido": 16.73,
    "primer nombre": 16.73,
    "segundo nombre": 16.73,
    "nombre completo": 41.73,
    "fecha expedicion": 13.27,
    "ciudad expedicion": 16.73,
    "departamento expedicion": 21.73,
    "genero": 10.0,
    "rango edad": 10.0,
    "ciiu": 5.0,
    "actividad economica": 75.0,
    "ciudad": 25.0,
    "departamento": 23.27,
    "codigo dane ciudad": 16.73,
    "codigo dane departamento": 21.73,
    "numero": 13.27,
    "tipo": 15.0,
    "fecha ultima actualizacion": 25.0,
    "numero de entidades reporta": 16.73,
    "direccion": 41.73,
    "zona": 8.27,
    "estrato": 16.73,
    "correo": 28.27,
}
ANCHO_MINIMO = 10.0
ANCHO_MAXIMO = 45.0
ANCHO_INCONSISTENCIAS = 25.0
