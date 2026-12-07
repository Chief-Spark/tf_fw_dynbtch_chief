"""Orquestación de la conversión (equivalente a ``AlistamientoServicio.generarXLSX``).

1. Descubre los insumos de cada solicitud en un directorio::

       CON_DATOS_<id>_<yyyyMMddHHmmss>.CSV        + .ESQUEMA  -> "Con datos ubicación"
       SIN_DATOS_<id>_<yyyyMMddHHmmss>.CSV        + .ESQUEMA  -> "Sin datos de ubicación"
       INCONSISTENCIA_<id>_<yyyyMMddHHmmss>.CSV   + .ESQUEMA  -> "Inconsistencias"
       (opcional) CON_DATOS_PERSONALIZADO_..., SIN_DATOS_PERSONALIZADO_...
       (opcional) variantes _PN_ / _PJ_ (persona natural / jurídica)

2. Genera un libro por solicitud (dos si hay archivos PN/PJ) con una hoja por
   insumo, usando el ESQUEMA para los encabezados y el CSV para los datos.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import constantes as C
from .esquema import Esquema, Subseccion, leer_esquema_datos, leer_esquema_inconsistencias
from .estadisticas import ModeloEstadisticas, validar_contra_hojas
from .generador_excel import GeneradorExcel
from .hoja_estadisticas import escribir_hoja_estadisticas
from .lector_csv import iterar_filas, leer_lineas

LOG = logging.getLogger(__name__)

_CODIGOS = "|".join(
    re.escape(t.codigo) for t in sorted(C.TIPOS_ARCHIVO, key=lambda t: -len(t.codigo))
)
PATRON_INSUMO = re.compile(
    rf"^(?P<codigo>{_CODIGOS})_(?P<id>\d+)(?:_(?P<pnpj>PN|PJ))?_(?P<fecha>\d{{14}})"
    rf"\.(?P<ext>CSV|ESQUEMA)$",
    re.IGNORECASE,
)
_TIPO_POR_CODIGO = {t.codigo: t for t in C.TIPOS_ARCHIVO}


@dataclass
class OpcionesConversion:
    separador: str = C.SEPARADOR_DEFECTO
    con_encabezado: bool = True
    codificacion: str = "auto"
    nombre_configuracion: str = ""
    orden_hojas: str = "EJEMPLO"
    columnas_excluir_inconsistencias: Sequence[str] = C.COLUMNAS_EXCLUIR_INCONSISTENCIAS_DEFECTO
    detectar_tipos: bool = False
    directorio_temporal: Optional[str] = None
    # True si los CSV traen campos entre comillas (UNLOAD ... CSV de Redshift)
    csv_entrecomillado: bool = False


@dataclass
class Solicitud:
    id: str
    fecha: str
    # (codigo, variante '' | 'PN' | 'PJ') -> ruta CSV
    datos: Dict[Tuple[str, str], Path] = field(default_factory=dict)
    # codigo -> ruta ESQUEMA
    esquemas: Dict[str, Path] = field(default_factory=dict)

    @property
    def variantes(self) -> List[str]:
        encontradas = {v for (_, v) in self.datos if v}
        return sorted(encontradas) if encontradas else [""]


@dataclass
class ResultadoConversion:
    archivo: Path
    solicitud: str
    hojas: Dict[str, int]


def descubrir_solicitudes(directorio: Path, solicitud_id: Optional[str] = None,
                          fecha: Optional[str] = None) -> List[Solicitud]:
    """Agrupa los archivos del directorio por (id solicitud, fecha)."""
    solicitudes: Dict[Tuple[str, str], Solicitud] = {}
    for ruta in sorted(Path(directorio).iterdir()):
        if not ruta.is_file():
            continue
        coincidencia = PATRON_INSUMO.match(ruta.name)
        if not coincidencia:
            continue
        sid, fec = coincidencia.group("id"), coincidencia.group("fecha")
        if (solicitud_id and sid != str(solicitud_id)) or (fecha and fec != fecha):
            continue
        codigo = coincidencia.group("codigo").upper()
        solicitud = solicitudes.setdefault((sid, fec), Solicitud(sid, fec))
        if coincidencia.group("ext").upper() == C.EXT_ESQUEMA:
            solicitud.esquemas[codigo] = ruta
        else:
            variante = (coincidencia.group("pnpj") or "").upper()
            solicitud.datos[(codigo, variante)] = ruta
    return [solicitudes[k] for k in sorted(solicitudes)]


def nombre_archivo_salida(solicitud: Solicitud, nombre_configuracion: str, variante: str) -> str:
    """``AlistamientoServicio.obtenerNombreArchivo("", solicitud, sufijo)``:

    ``Reconocer_<configuracion>_<id>[_PN|_PJ]_<yyyyMMddHHmmss>.xlsx``
    """
    partes = [C.PREFIJO_SALIDA]
    if nombre_configuracion:
        partes.append(nombre_configuracion)
    partes.append(solicitud.id)
    if variante:
        partes.append(variante)
    partes.append(solicitud.fecha)
    return C.SEP_NOMBRE.join(partes) + "." + C.EXT_SALIDA


def _filtrar_inconsistencias(esquema: Esquema,
                             excluir: Sequence[str]) -> Tuple[Esquema, Optional[List[int]]]:
    excluir_norm = {e.strip().upper() for e in excluir if e and e.strip()}
    if not excluir_norm:
        return esquema, None
    columnas = esquema.columnas
    indices = [i for i, c in enumerate(columnas) if c.nombre.upper() not in excluir_norm]
    if len(indices) == len(columnas):
        return esquema, None
    return Esquema([Subseccion(" ", [columnas[i] for i in indices])]), indices


def _orden_hojas(opciones: OpcionesConversion) -> Tuple[str, ...]:
    if opciones.orden_hojas.upper() not in C.ORDEN_HOJAS:
        raise ValueError(f"orden_hojas inválido: {opciones.orden_hojas!r} "
                         f"(valores: {', '.join(C.ORDEN_HOJAS)})")
    return C.ORDEN_HOJAS[opciones.orden_hojas.upper()]


def leer_esquemas(rutas: Dict[str, Path], opciones: OpcionesConversion) -> Dict[str, Esquema]:
    """Lee los archivos ``.ESQUEMA`` (clave: código de tipo de archivo, ej. ``CON_DATOS``)."""
    esquemas: Dict[str, Esquema] = {}
    for codigo, ruta in rutas.items():
        lineas = leer_lineas(ruta, opciones.codificacion)
        tipo = _TIPO_POR_CODIGO[codigo]
        esquemas[codigo] = (leer_esquema_inconsistencias(lineas, opciones.separador)
                            if tipo.es_inconsistencia
                            else leer_esquema_datos(lineas, opciones.separador))
    return esquemas


def convertir_solicitud(solicitud: Solicitud, directorio_salida: Path,
                        opciones: OpcionesConversion,
                        nombre_salida: Optional[str] = None) -> List[ResultadoConversion]:
    """Genera el/los libros Excel de una solicitud a partir de CSV + archivos ``.ESQUEMA``."""
    _orden_hojas(opciones)  # falla antes de leer nada si el valor no es válido
    # Esquemas (uno por tipo de archivo, compartidos entre PN y PJ)
    esquemas = leer_esquemas(solicitud.esquemas, opciones)
    return convertir_con_esquemas(solicitud, esquemas, directorio_salida, opciones, nombre_salida)


def convertir_con_esquemas(solicitud: Solicitud, esquemas: Dict[str, Esquema],
                           directorio_salida: Path, opciones: OpcionesConversion,
                           nombre_salida: Optional[str] = None,
                           estadisticas: Optional[ModeloEstadisticas] = None) -> List[ResultadoConversion]:
    """Genera el/los libros Excel de una solicitud con los ``Esquema`` ya construidos.

    ``esquemas`` va por código de tipo de archivo (``CON_DATOS``, ``SIN_DATOS``,
    ``INCONSISTENCIA``...). Lo usan ``convertir_solicitud`` (esquemas leídos de
    archivos ``.ESQUEMA``) y ``salidas_producto`` (esquemas del JSON del producto).

    Con ``estadisticas`` el libro lleva la hoja "Estadísticas" como primera hoja. Sus
    cifras se comparan con las filas escritas en las hojas de datos antes de guardar:
    si no cuadran no se deja ningún .xlsx.
    """
    orden = _orden_hojas(opciones)

    es_sarlaft = "SARLAFT" in opciones.nombre_configuracion.upper()
    variantes = solicitud.variantes
    if nombre_salida and len(variantes) > 1:
        raise ValueError("nombre_salida no aplica cuando se generan archivos PN y PJ")

    resultados: List[ResultadoConversion] = []
    Path(directorio_salida).mkdir(parents=True, exist_ok=True)
    for variante in variantes:
        destino = Path(directorio_salida) / (
            nombre_salida or nombre_archivo_salida(solicitud, opciones.nombre_configuracion, variante))
        LOG.info("Generando %s", destino)
        generador = GeneradorExcel(destino, opciones.detectar_tipos, opciones.directorio_temporal)
        hojas: Dict[str, int] = {}
        filas_por_tipo: Dict[str, int] = {}
        try:
            if estadisticas is not None:
                escribir_hoja_estadisticas(generador, estadisticas)
            for clave in orden:
                tipo = _TIPO_POR_CODIGO[clave]
                # Las inconsistencias no tienen variante PN/PJ
                ruta_csv = (solicitud.datos.get((clave, ""))
                            if tipo.es_inconsistencia
                            else solicitud.datos.get((clave, variante)))
                if ruta_csv is None:
                    continue
                if clave not in esquemas:
                    raise FileNotFoundError(
                        f"Falta el archivo ESQUEMA de {clave} para la solicitud {solicitud.id}")
                esquema, indices = esquemas[clave], None
                if tipo.es_inconsistencia:
                    esquema, indices = _filtrar_inconsistencias(
                        esquema, opciones.columnas_excluir_inconsistencias)
                nombre_hoja = tipo.nombre_hoja
                if es_sarlaft and tipo is C.CON_DATOS:
                    nombre_hoja = C.NOMBRE_HOJA_SARLAFT
                filas = iterar_filas(ruta_csv, opciones.separador, opciones.con_encabezado,
                                     opciones.codificacion, opciones.csv_entrecomillado)
                hojas[nombre_hoja] = generador.agregar_hoja_datos(
                    nombre_hoja, esquema, filas, tipo.es_inconsistencia, indices)
                filas_por_tipo[clave] = hojas[nombre_hoja]
            if estadisticas is not None:
                validar_contra_hojas(estadisticas, filas_por_tipo)
        except BaseException:
            # No se deja un .xlsx a medias: se descartan los temporales de openpyxl.
            generador.descartar()
            raise
        if not hojas:
            generador.descartar()
            raise FileNotFoundError(
                f"La solicitud {solicitud.id} no tiene archivos CSV para convertir")
        generador.cerrar()
        resultados.append(ResultadoConversion(destino, solicitud.id, hojas))
    return resultados


def convertir_directorio(directorio_entrada: Path, directorio_salida: Path,
                         opciones: Optional[OpcionesConversion] = None,
                         solicitud_id: Optional[str] = None, fecha: Optional[str] = None,
                         nombre_salida: Optional[str] = None) -> List[ResultadoConversion]:
    """Convierte todas las solicitudes encontradas (o solo la indicada)."""
    opciones = opciones or OpcionesConversion()
    solicitudes = descubrir_solicitudes(Path(directorio_entrada), solicitud_id, fecha)
    if not solicitudes:
        raise FileNotFoundError(
            f"No se encontraron insumos <TIPO>_<id>_<fecha>.CSV/.ESQUEMA en {directorio_entrada}")
    if nombre_salida and len(solicitudes) > 1:
        raise ValueError("nombre_salida solo aplica cuando se procesa una única solicitud")
    resultados: List[ResultadoConversion] = []
    for solicitud in solicitudes:
        resultados.extend(convertir_solicitud(solicitud, Path(directorio_salida), opciones,
                                              nombre_salida))
    return resultados
