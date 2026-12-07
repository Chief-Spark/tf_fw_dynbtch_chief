"""Lectura de archivos ``.ESQUEMA`` y construcción de los nombres de columna.

Formato de un ESQUEMA de datos (CON_DATOS / SIN_DATOS / *_PERSONALIZADO)::

    Subseccion;Tabla;Campo;NombreColumna;Tipo;Longitud
    Datos de identificacion;AGSB_DI;DB_TIP_ID;Tipo id 001;VARCHAR;10

Formato del ESQUEMA de inconsistencias::

    Columna;Tipo;Longitud
    ID_SOLICITUD;VARCHAR;15

Equivalencias Java (AlistamientoServicio):
- ``obtenerSubseccionColumnas`` / ``obtenerColumnas``  -> :func:`leer_esquema_datos`
- ``obtenerColumnasSimple``                            -> :func:`leer_esquema_inconsistencias`
- ``nombreColumna``                                    -> :func:`nombre_columna`
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

_SUFIJO_OCURRENCIA = re.compile(r"^(?P<base>.*?)\s*(?P<num>\d{3})$")


@dataclass
class Columna:
    nombre: str
    subseccion: str
    longitud: Optional[int] = None
    campo: str = ""


@dataclass
class Subseccion:
    nombre: str
    columnas: List[Columna] = field(default_factory=list)


@dataclass
class Esquema:
    subsecciones: List[Subseccion]

    @property
    def columnas(self) -> List[Columna]:
        return [c for s in self.subsecciones for c in s.columnas]


def _a_entero(valor: str) -> Optional[int]:
    try:
        return int(valor.strip())
    except (TypeError, ValueError):
        return None


def nombre_columna(columna: str, subseccion: str) -> str:
    """Construye el nombre visible de la columna.

    Replica ``AlistamientoServicio.nombreColumna``. El sufijo de 3 dígitos
    (``001``) indica la ocurrencia del dato:

    ============================  =========================  =============================
    Subsección                    ESQUEMA                    Excel
    ============================  =========================  =============================
    Datos de identificacion       ``Tipo id 001``            ``Tipo id``
    Telefonos                     ``Ciudad 001``             ``Ciudad Telefono 1``
    Direcciones                   ``Ciudad 001``             ``Ciudad Direccion 1``
    Direcciones                   ``Direccion 001``          ``Direccion 1``
    Datos adicionales             ``Correo 001``             ``Correo  1`` (doble espacio)
    ============================  =========================  =============================

    Para ocurrencias 001..009 el resultado es idéntico al de Java. Para
    ocurrencias >= 010 Java generaba nombres truncados (``Ciudad Telefono10``);
    aquí se genera ``Ciudad Telefono 10``.
    """
    columna = columna.strip()
    coincidencia = _SUFIJO_OCURRENCIA.match(columna)
    if not coincidencia:
        # Java aplicaba recortes de caracteres aun sin sufijo, lo que
        # mutilaba el nombre; se conserva tal cual.
        return columna

    base = coincidencia.group("base").strip()
    numero = int(coincidencia.group("num"))
    sub = subseccion.strip().lower()

    if sub == "telefonos":
        return f"{base} Telefono {numero}"
    if sub == "direcciones" and "Direccion" not in base and "Zona" not in base:
        return f"{base} Direccion {numero}"
    if "identificacion" in sub:
        return base
    if "adicionales" in sub:
        return f"{base}  {numero}"
    return f"{base} {numero}"


def _lineas_utiles(lineas: Iterable[str]) -> List[str]:
    return [linea.rstrip("\r\n") for linea in lineas if linea.strip()]


def leer_esquema_datos(lineas: Iterable[str], separador: str = ";") -> Esquema:
    """Agrupa las columnas por subsección conservando el orden del archivo."""
    subsecciones: List[Subseccion] = []
    actual: Optional[Subseccion] = None
    for numero, linea in enumerate(_lineas_utiles(lineas), start=1):
        partes = [p.strip() for p in linea.split(separador)]
        if len(partes) < 4:
            raise ValueError(
                f"Línea {numero} del ESQUEMA con formato inválido "
                f"(se esperan al menos 4 campos): {linea!r}"
            )
        nombre_sub = partes[0]
        if actual is None or actual.nombre != nombre_sub:
            actual = Subseccion(nombre_sub)
            subsecciones.append(actual)
        actual.columnas.append(
            Columna(
                nombre=nombre_columna(partes[3], nombre_sub),
                subseccion=nombre_sub,
                longitud=_a_entero(partes[5]) if len(partes) > 5 else None,
                campo=partes[2],
            )
        )
    if not subsecciones:
        raise ValueError("El archivo ESQUEMA no contiene columnas")
    return Esquema(subsecciones)


def leer_esquema_inconsistencias(lineas: Iterable[str], separador: str = ";") -> Esquema:
    """Una sola subsección sin título; el nombre es el primer campo."""
    columnas: List[Columna] = []
    for linea in _lineas_utiles(lineas):
        partes = [p.strip() for p in linea.split(separador)]
        columnas.append(
            Columna(
                nombre=partes[0],
                subseccion=" ",
                longitud=_a_entero(partes[2]) if len(partes) > 2 else None,
                campo=partes[0],
            )
        )
    if not columnas:
        raise ValueError("El archivo ESQUEMA de inconsistencias no contiene columnas")
    return Esquema([Subseccion(" ", columnas)])
