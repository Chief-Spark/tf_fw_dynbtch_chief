"""Modelo de la hoja "Estadísticas" a partir del CSV ``.OUT3`` de un producto.

El SP ``sp_<producto>_estadisticas`` deja en S3 un CSV en formato largo::

    seccion;orden;clave;etiqueta;cantidad

``seccion`` es ``TABLA`` (cifras de la tabla) o el identificador de un gráfico
(``EDAD``, ``GENERO``, ``CIUDAD_TEL1``, ``CIUDAD_DIR1``, ``CANT_DIR``, ``CANT_TEL``).
El CSV solo trae cantidades; las etiquetas de la tabla, el denominador de cada
porcentaje y la definición de los gráficos están en ``resources/estadisticas.json``.

Este módulo no escribe Excel: arma un :class:`ModeloEstadisticas` que consume
``hoja_estadisticas``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .lector_csv import iterar_filas, leer_encabezado

LOG = logging.getLogger(__name__)

ENCABEZADO_CSV: Tuple[str, ...] = ("seccion", "orden", "clave", "etiqueta", "cantidad")
SECCION_TABLA = "TABLA"
VERSION_DEFINICION = 1
RutaArchivo = Union[str, Path]


class ErrorEstadisticas(ValueError):
    """El CSV de estadísticas o su definición no son válidos."""


@dataclass(frozen=True)
class FilaTabla:
    clave: str
    etiqueta: str
    cantidad: int
    porcentaje: Optional[float]  # fracción (0.1234 = 12,34 %); None si la fila no lleva %
    estilo: str


@dataclass(frozen=True)
class Grafico:
    id: str
    titulo: str
    tipo: str  # "torta" | "barras"
    categorias: Tuple[str, ...]
    valores: Tuple[int, ...]
    ubicacion: Tuple[int, int]  # (fila de gráficos, columna), base 0
    angulo_inicial: int = 0  # grados de giro de la primera porción (solo tortas)


@dataclass
class ModeloEstadisticas:
    titulo: str
    encabezado_cantidad: str
    encabezado_porcentaje: str
    filas: List[FilaTabla]
    graficos: List[Grafico]
    valores: Dict[str, int] = field(default_factory=dict)  # clave de TABLA -> cantidad


# --------------------------------------------------------------- definición
def _leer_recurso(nombre: str) -> Dict[str, Any]:
    recurso = resources.files(__package__) / "resources" / nombre
    try:
        return json.loads(recurso.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ErrorEstadisticas("No se pudo leer resources/%s: %s" % (nombre, exc))


def cargar_definicion() -> Dict[str, Any]:
    definicion = _leer_recurso("estadisticas.json")
    if definicion.get("version") != VERSION_DEFINICION:
        raise ErrorEstadisticas("estadisticas.json: versión %r no soportada (se espera %d)"
                                % (definicion.get("version"), VERSION_DEFINICION))
    claves = [fila["clave"] for fila in definicion["tabla"]]
    if len(set(claves)) != len(claves):
        raise ErrorEstadisticas("estadisticas.json: hay claves repetidas en la tabla")
    for fila in definicion["tabla"]:
        if fila["base"] is not None and fila["base"] not in claves:
            raise ErrorEstadisticas("estadisticas.json: la base %r de %s no existe"
                                    % (fila["base"], fila["clave"]))
    return definicion


def cargar_ayudas() -> Dict[str, Any]:
    return _leer_recurso("ayudas.json")


def configuracion_producto(definicion: Dict[str, Any], codigo_producto: str) -> Dict[str, Any]:
    try:
        return definicion["productos"][codigo_producto]
    except KeyError:
        raise ErrorEstadisticas(
            "estadisticas.json no tiene configuración para el producto %r (disponibles: %s)"
            % (codigo_producto, ", ".join(sorted(definicion["productos"]))))


# --------------------------------------------------------------------- CSV
@dataclass
class DatosCsv:
    # seccion -> lista de (orden, clave, etiqueta, cantidad) en el orden del archivo
    secciones: Dict[str, List[Tuple[int, str, str, int]]]


def validar_encabezado(ruta: RutaArchivo, separador: str = ";", codificacion: str = "auto") -> None:
    """La primera línea del CSV debe ser exactamente ``seccion;orden;clave;etiqueta;cantidad``."""
    encabezado = leer_encabezado(ruta, separador, codificacion, True)
    if encabezado is None:
        raise ErrorEstadisticas("El CSV de estadísticas está vacío (se espera al menos el encabezado)")
    if [c.lower() for c in encabezado] != list(ENCABEZADO_CSV):
        raise ErrorEstadisticas("El encabezado del CSV de estadísticas es %r y se espera %r"
                                % (encabezado, list(ENCABEZADO_CSV)))


def leer_csv(ruta: RutaArchivo, separador: str = ";", codificacion: str = "auto") -> DatosCsv:
    validar_encabezado(ruta, separador, codificacion)
    secciones: Dict[str, List[Tuple[int, str, str, int]]] = {}
    vistas = set()
    for numero, campos in enumerate(iterar_filas(ruta, separador, True, codificacion, True), start=2):
        if len(campos) != len(ENCABEZADO_CSV):
            raise ErrorEstadisticas("Línea %d del CSV de estadísticas: %d campos y se esperan %d"
                                    % (numero, len(campos), len(ENCABEZADO_CSV)))
        seccion, orden, clave, etiqueta, cantidad = campos
        try:
            orden_n, cantidad_n = int(orden), int(cantidad)
        except ValueError:
            raise ErrorEstadisticas("Línea %d del CSV de estadísticas: orden o cantidad no son enteros (%r, %r)"
                                    % (numero, orden, cantidad))
        if cantidad_n < 0:
            raise ErrorEstadisticas("Línea %d del CSV de estadísticas: cantidad negativa (%d)" % (numero, cantidad_n))
        llave = (seccion.upper(), clave if seccion.upper() == SECCION_TABLA else (clave, etiqueta))
        if llave in vistas:
            raise ErrorEstadisticas("Línea %d del CSV de estadísticas: fila repetida %s/%s"
                                    % (numero, seccion, clave or etiqueta))
        vistas.add(llave)
        secciones.setdefault(seccion.upper(), []).append((orden_n, clave, etiqueta, cantidad_n))
    return DatosCsv(secciones)


# ------------------------------------------------------------------- modelo
def _porcentaje(cantidad: int, base: int) -> float:
    return cantidad / base if base else 0.0


def _categorias_fijas(grafico: Dict[str, Any], observadas: Sequence[Tuple[int, str, str, int]]
                      ) -> Tuple[Tuple[str, ...], Tuple[int, ...]]:
    """Categorías de la definición (con 0 si faltan) más las que traiga el CSV, de mayor a menor."""
    por_clave = {clave: cantidad for _, clave, _, cantidad in observadas}
    fijas = list(grafico["categorias"])
    extras = [clave for _, clave, _, _ in observadas if clave not in fijas]
    if extras:
        LOG.warning("Gráfico %s: categorías fuera de la definición %s", grafico["id"], extras)
    ordenadas = sorted(fijas + extras, key=lambda c: (-por_clave.get(c, 0), (fijas + extras).index(c)))
    return tuple(ordenadas), tuple(por_clave.get(c, 0) for c in ordenadas)


def _categorias_observadas(observadas: Sequence[Tuple[int, str, str, int]], limite: Optional[int]
                           ) -> Tuple[Tuple[str, ...], Tuple[int, ...]]:
    filas = sorted(((etiqueta or clave, cantidad) for _, clave, etiqueta, cantidad in observadas),
                   key=lambda f: (-f[1], f[0]))
    if limite:
        filas = filas[:limite]
    if not filas:
        return ("Sin datos",), (0,)
    return tuple(f[0] for f in filas), tuple(f[1] for f in filas)


def construir_modelo(codigo_producto: str, datos: DatosCsv) -> Optional[ModeloEstadisticas]:
    """Aplica la definición al CSV. Devuelve el modelo (con o sin gráficos según el producto)."""
    definicion = cargar_definicion()
    producto = configuracion_producto(definicion, codigo_producto)

    tabla_csv = {clave: cantidad for _, clave, _, cantidad in datos.secciones.get(SECCION_TABLA, [])}
    faltantes = [f["clave"] for f in definicion["tabla"] if f["clave"] not in tabla_csv]
    if faltantes:
        raise ErrorEstadisticas("%s: el CSV de estadísticas no trae las filas de la tabla %s"
                                % (codigo_producto, ", ".join(faltantes)))
    sobrantes = sorted(set(tabla_csv) - {f["clave"] for f in definicion["tabla"]})
    if sobrantes:
        LOG.warning("%s: filas de TABLA sin definición (se ignoran): %s", codigo_producto, sobrantes)

    filas: List[FilaTabla] = []
    for fila in definicion["tabla"]:
        cantidad = tabla_csv[fila["clave"]]
        base = fila["base"]
        porcentaje = None if base is None else _porcentaje(cantidad, tabla_csv[base])
        filas.append(FilaTabla(fila["clave"], fila["etiqueta"], cantidad, porcentaje, fila["estilo"]))

    graficos: List[Grafico] = []
    if producto.get("graficos", True):
        for grafico in definicion["graficos"]:
            graficos.append(_construir_grafico(grafico, producto, datos, tabla_csv))

    return ModeloEstadisticas(
        titulo=definicion["titulo"],
        encabezado_cantidad=definicion["encabezados"]["cantidad"],
        encabezado_porcentaje=definicion["encabezados"]["porcentaje"],
        filas=filas,
        graficos=graficos,
        valores=tabla_csv,
    )


def _construir_grafico(grafico: Dict[str, Any], producto: Dict[str, Any], datos: DatosCsv,
                       tabla_csv: Dict[str, int]) -> Grafico:
    ubicacion = (grafico["ubicacion"][0], grafico["ubicacion"][1])
    observadas = datos.secciones.get(grafico.get("seccion", ""), [])

    if "tabla" in grafico:  # torta armada con filas de la tabla (Resultados del proceso)
        categorias = tuple(item["etiqueta"] for item in grafico["tabla"])
        valores = tuple(tabla_csv[item["clave"]] for item in grafico["tabla"])
    elif "cantidad_de" in grafico:  # "al menos N": 1..max_N del producto
        maximo = producto["max_direcciones" if grafico["cantidad_de"] == "direcciones" else "max_telefonos"]
        sufijo = "Direccion(es)" if grafico["cantidad_de"] == "direcciones" else "Telefono(s)"
        por_clave = {clave: cantidad for _, clave, _, cantidad in observadas}
        extras = sorted(int(c) for c in por_clave if c.isdigit() and int(c) > maximo)
        if extras:
            LOG.warning("Gráfico %s: valores %s superan el máximo %d del producto y se ignoran",
                        grafico["id"], extras, maximo)
        categorias = tuple("%d %s" % (n, sufijo) for n in range(1, maximo + 1))
        valores = tuple(por_clave.get(str(n), 0) for n in range(1, maximo + 1))
    elif "categorias" in grafico:  # categorías fijas (edad)
        categorias, valores = _categorias_fijas(grafico, observadas)
    else:  # categorías que vienen de los datos (ciudades, género)
        categorias, valores = _categorias_observadas(observadas, grafico.get("limite"))
    return Grafico(grafico["id"], grafico["titulo"], grafico["tipo"], categorias, valores, ubicacion,
                   int(grafico.get("angulo_inicial", 0)))


# ------------------------------------------------------------ validaciones
def validar_contra_hojas(modelo: ModeloEstadisticas, filas_hojas: Dict[str, int]) -> None:
    """Las cifras de la tabla deben cuadrar con las filas que se escribieron en las hojas.

    :param filas_hojas: ``{"CON_DATOS": n, "SIN_DATOS": n, "INCONSISTENCIA": n}``
    """
    esperado = (("REG_CON_DATOS", "CON_DATOS", "Con datos ubicación"),
                ("REG_SIN_DATOS", "SIN_DATOS", "Sin datos de ubicación"),
                ("REG_INC", "INCONSISTENCIA", "Inconsistencias"))
    errores = []
    for clave, tipo, hoja in esperado:
        en_csv, en_hoja = modelo.valores[clave], filas_hojas.get(tipo, 0)
        if en_csv != en_hoja:
            errores.append("%s: estadísticas=%d, filas de la hoja '%s'=%d" % (clave, en_csv, hoja, en_hoja))
    if errores:
        raise ErrorEstadisticas("Las estadísticas no cuadran con las hojas del libro (" + "; ".join(errores) + ")")
    validos = modelo.valores["REG_VALIDOS"]
    if validos != modelo.valores["REG_CON_DATOS"] + modelo.valores["REG_SIN_DATOS"]:
        LOG.warning("REG_VALIDOS=%d y con datos + sin datos=%d: hay registros del .val que no están en "
                    "mat_info_basica y no salen en ninguna hoja", validos,
                    modelo.valores["REG_CON_DATOS"] + modelo.valores["REG_SIN_DATOS"])
