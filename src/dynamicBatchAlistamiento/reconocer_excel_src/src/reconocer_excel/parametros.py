"""Parámetros comunes para la ejecución local (CLI) y en AWS Glue.

AWS Glue entrega los argumentos del job como ``--clave valor``; se usa
``argparse.parse_known_args`` para ignorar los argumentos propios de Glue
(``--JOB_NAME``, ``--job-bookmark-option``, ``--scriptLocation``, ...).
"""
from __future__ import annotations

import argparse
from typing import List, Optional, Sequence, Tuple

from . import constantes as C
from .conversor import OpcionesConversion


def _booleano(valor: str) -> bool:
    texto = str(valor).strip().lower()
    if texto in ("true", "1", "si", "sí", "yes", "y", "s"):
        return True
    if texto in ("false", "0", "no", "n"):
        return False
    raise argparse.ArgumentTypeError(f"Valor booleano inválido: {valor!r} (use true/false)")


def construir_parser(descripcion: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=descripcion)
    p.add_argument("--entrada", required=True,
                   help="Directorio local o prefijo s3://bucket/ruta/ con los CSV y ESQUEMA")
    p.add_argument("--salida", required=True,
                   help="Directorio local o prefijo s3://bucket/ruta/ donde dejar el .xlsx")
    p.add_argument("--solicitud_id", default="", help="Procesar solo esta solicitud (ej. 4421)")
    p.add_argument("--fecha", default="", help="Procesar solo esta fecha yyyyMMddHHmmss")
    p.add_argument("--nombre_configuracion", default="",
                   help="Nombre de la configuración/plantilla (ej. Esencial-ConOrigen). "
                        "Forma parte del nombre del archivo; si contiene SARLAFT la hoja de "
                        "con datos se llama 'Salida SARLAFT'")
    p.add_argument("--nombre_salida", default="", help="Nombre fijo del .xlsx (una sola solicitud)")
    p.add_argument("--separador", default=C.SEPARADOR_DEFECTO)
    p.add_argument("--con_encabezado", type=_booleano, default=True,
                   help="true si la primera línea del CSV es un encabezado a descartar")
    p.add_argument("--codificacion", default="auto", help="auto | utf-8 | latin-1 | cp1252 ...")
    p.add_argument("--orden_hojas", default="EJEMPLO", choices=sorted(C.ORDEN_HOJAS),
                   type=str.upper)
    p.add_argument("--columnas_excluir_inconsistencias",
                   default=",".join(C.COLUMNAS_EXCLUIR_INCONSISTENCIAS_DEFECTO),
                   help="Columnas del CSV de inconsistencias que no se muestran "
                        "(use NINGUNA para mostrar todas, como la plantilla Java)")
    p.add_argument("--detectar_tipos", type=_booleano, default=False,
                   help="Escribir como número los valores numéricos sin ceros a la izquierda")
    p.add_argument("--kms_key_id", default="", help="KMS key para cifrar el objeto subido a S3")
    p.add_argument("--nivel_log", default="INFO")
    return p


def parsear(parser: argparse.ArgumentParser,
            argv: Optional[Sequence[str]] = None) -> Tuple[argparse.Namespace, List[str]]:
    return parser.parse_known_args(argv)


def opciones_desde_args(args: argparse.Namespace,
                        directorio_temporal: Optional[str] = None) -> OpcionesConversion:
    texto = args.columnas_excluir_inconsistencias.strip()
    # Glue no admite argumentos con valor vacío, por eso existe la palabra NINGUNA
    excluir = [] if texto.upper() in ("", "NINGUNA") else [
        c.strip() for c in texto.split(",") if c.strip()]
    return OpcionesConversion(
        separador=args.separador,
        con_encabezado=args.con_encabezado,
        codificacion=args.codificacion,
        nombre_configuracion=args.nombre_configuracion.strip(),
        orden_hojas=args.orden_hojas,
        columnas_excluir_inconsistencias=excluir,
        detectar_tipos=args.detectar_tipos,
        directorio_temporal=directorio_temporal,
    )
