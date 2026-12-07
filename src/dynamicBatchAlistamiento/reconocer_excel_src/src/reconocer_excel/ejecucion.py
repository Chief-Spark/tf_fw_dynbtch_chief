"""Punto de entrada único: ejecución local o en AWS Glue (Python shell).

- Si ``--entrada`` es ``s3://...`` se descargan los insumos a un directorio
  temporal (``/tmp`` en Glue).
- Si ``--salida`` es ``s3://...`` el .xlsx se genera en temporal y se sube.
"""
from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence

import openpyxl

from .almacenamiento_s3 import descargar_prefijo, es_s3, subir_archivo
from .conversor import PATRON_INSUMO, convertir_directorio
from .parametros import construir_parser, opciones_desde_args, parsear

LOG = logging.getLogger("reconocer_excel")


def ejecutar(argv: Optional[Sequence[str]] = None) -> List[str]:
    parser = construir_parser("Convierte salidas batch de Reconocer (CSV + ESQUEMA) a Excel")
    args, ignorados = parsear(parser, argv)
    logging.basicConfig(level=getattr(logging, args.nivel_log.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
                        stream=sys.stdout, force=True)
    if ignorados:
        LOG.debug("Argumentos ignorados: %s", ignorados)
    LOG.info("openpyxl %s", openpyxl.__version__)

    trabajo = Path(tempfile.mkdtemp(prefix="reconocer_excel_"))
    try:
        # 1. Insumos
        if es_s3(args.entrada):
            entrada = trabajo / "entrada"
            archivos = descargar_prefijo(args.entrada, entrada, PATRON_INSUMO)
            LOG.info("%d archivos descargados de %s", len(archivos), args.entrada)
        else:
            entrada = Path(args.entrada)
            if not entrada.is_dir():
                raise FileNotFoundError(f"No existe el directorio de entrada {entrada}")

        # 2. Conversión
        salida_s3 = es_s3(args.salida)
        salida = trabajo / "salida" if salida_s3 else Path(args.salida)
        temporal = trabajo / "openpyxl"
        temporal.mkdir(parents=True, exist_ok=True)
        opciones = opciones_desde_args(args, str(temporal))
        resultados = convertir_directorio(entrada, salida, opciones,
                                          args.solicitud_id or None, args.fecha or None,
                                          args.nombre_salida or None)

        # 3. Publicación
        publicados: List[str] = []
        for resultado in resultados:
            destino = (subir_archivo(resultado.archivo, args.salida, args.kms_key_id or None)
                       if salida_s3 else str(resultado.archivo))
            publicados.append(destino)
            LOG.info("RESULTADO %s", json.dumps(
                {"solicitud": resultado.solicitud, "archivo": destino, "hojas": resultado.hojas},
                ensure_ascii=False))
        return publicados
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        ejecutar(argv)
        return 0
    except Exception:  # noqa: BLE001 - se registra y se devuelve código de error
        LOG.exception("La conversión falló")
        return 1
