"""Operaciones mínimas sobre Amazon S3 (boto3 viene incluido en AWS Glue)."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import List, Optional, Tuple

LOG = logging.getLogger(__name__)

_URI = re.compile(r"^s3://(?P<bucket>[^/]+)/?(?P<clave>.*)$")


def es_s3(uri: str) -> bool:
    return str(uri).lower().startswith("s3://")


def separar_uri(uri: str) -> Tuple[str, str]:
    coincidencia = _URI.match(uri.strip())
    if not coincidencia:
        raise ValueError(f"URI S3 inválida: {uri!r}")
    return coincidencia.group("bucket"), coincidencia.group("clave")


def _cliente():
    import boto3  # importación diferida: no se necesita para ejecución local

    return boto3.client("s3")


def descargar_prefijo(uri_prefijo: str, destino: Path, patron: re.Pattern) -> List[Path]:
    """Descarga los objetos del nivel indicado (no recursivo) cuyo nombre
    coincide con ``patron`` (CSV y ESQUEMA de Reconocer)."""
    bucket, prefijo = separar_uri(uri_prefijo)
    if prefijo and not prefijo.endswith("/"):
        prefijo += "/"
    cliente = _cliente()
    destino.mkdir(parents=True, exist_ok=True)
    descargados: List[Path] = []
    paginador = cliente.get_paginator("list_objects_v2")
    for pagina in paginador.paginate(Bucket=bucket, Prefix=prefijo, Delimiter="/"):
        for objeto in pagina.get("Contents", []):
            nombre = objeto["Key"][len(prefijo):]
            if not nombre or "/" in nombre:
                continue
            if not patron.match(nombre):
                continue
            local = destino / nombre
            LOG.info("Descargando s3://%s/%s (%d bytes)", bucket, objeto["Key"], objeto["Size"])
            cliente.download_file(bucket, objeto["Key"], str(local))
            descargados.append(local)
    return descargados


def subir_archivo(local: Path, uri_prefijo: str, kms_key_id: Optional[str] = None) -> str:
    bucket, prefijo = separar_uri(uri_prefijo)
    if prefijo and not prefijo.endswith("/"):
        prefijo += "/"
    clave = f"{prefijo}{local.name}"
    extra = {"ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    if kms_key_id:
        extra.update({"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": kms_key_id})
    else:
        extra["ServerSideEncryption"] = "AES256"
    _cliente().upload_file(str(local), bucket, clave, ExtraArgs=extra)
    uri = f"s3://{bucket}/{clave}"
    LOG.info("Archivo publicado en %s", uri)
    return uri
