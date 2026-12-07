"""
Glue job "alistamiento": convierte a Excel las salidas que ya concatenó ``output_merge.py``.

Corre DESPUES de ``output_merge`` y solo para productos con ``formato: xlsx`` en el bloque
``salidas`` del YAML. En ese modo ``output_merge`` deja las salidas OUT1/OUT2/OUT99 (y OUT3) como
CSV en un prefijo intermedio (``<OUTPUT_BASE_PREFIX>_excel/``) y termina sin copiar ni registrar nada.
Este job:

1. Valida las carpetas de ``FOLDER_CONFIG`` (``plan_excel``).
2. Publica un unico ``<base>_<PPxxxxxxxxxx>.xlsx`` en ``OUTPUT_BASE_PREFIX``; si alguna salida no
   cabe en una hoja del libro, publica los CSV con el nombre de cada hoja (``publicacion``).
3. Copia lo publicado al destino de Business_Table con SSE-KMS y lo registra en ObjectTracking
   (``entrega``).

Si ``FOLDER_CONFIG`` no pide ``xlsx`` el job termina sin hacer nada.
"""

import json
import sys

import boto3
from awsglue.utils import getResolvedOptions

from entrega import ReglasSalida, copiar_al_destino, registrar_en_object_tracking
from object_tracking_writer import ObjectTrackingWriter
from plan_excel import ErrorConfiguracionExcel, es_modo_excel, planear_excel
from publicacion import Rutas, publicar_salida

args = getResolvedOptions(
    sys.argv,
    [
        "S3_DESTINATION_BUCKET",
        "S3_SOURCE_BUCKET",
        "OUTPUT_BASE_PREFIX",
        "FOLDER_CONFIG",
        "S3_TRIGGER_BUCKET",
        "TRIGGER_KEY",
        "OBJECT_TRACKING_TABLE",
        "BUSINESS_TABLE",
        "NOMBRE_PRODUCTO",
        "PAQUETE_ID",
    ],
)


def resolver_carpetas(folder_config) -> list:
    """FOLDER_CONFIG -> [(folder_path, headers, extension)]; el modo discovery no aplica a Excel."""
    trabajo = []
    for cfg in folder_config:
        if cfg.get("discover_prefix"):
            raise ErrorConfiguracionExcel("formato xlsx no esta soportado en modo discovery")
        trabajo.append((cfg["folder_path"], cfg["headers"], cfg["extension"]))
    return trabajo


def pipeline():
    """Publica el .xlsx (o los CSV si no caben), lo copia al destino final y lo registra."""
    try:
        folder_config = json.loads(args["FOLDER_CONFIG"])
        print("Starting alistamiento (CSV -> Excel)")
        print(f"Folder config: {folder_config}")
        writer = ObjectTrackingWriter(
            boto3.resource("dynamodb"), args["OBJECT_TRACKING_TABLE"], args["BUSINESS_TABLE"]
        )
        reglas = ReglasSalida.desde_business_table(writer, args["NOMBRE_PRODUCTO"])

        folder_work = resolver_carpetas(folder_config)
        if not es_modo_excel(folder_work):
            print("FOLDER_CONFIG does not ask for 'xlsx'. Nothing to do.")
            return
        plan = planear_excel(folder_work)
        print(f"Excel mode: {plan.codigo_producto} -> {plan.nombre_xlsx}")

        s3_config = boto3.session.Config(retries={"max_attempts": 10, "mode": "standard"})
        rutas = Rutas(
            boto3.client("s3", config=s3_config),
            args["S3_DESTINATION_BUCKET"],
            args["S3_SOURCE_BUCKET"],
            args["OUTPUT_BASE_PREFIX"],
        )
        claves_salida, son_csv = publicar_salida(rutas, plan)

        if not reglas.destino_bucket_prefijo()[0]:
            print("\nNo final destination specified, skipping copy step")
            return
        copiar_al_destino(rutas, reglas, claves_salida, son_csv, args["S3_TRIGGER_BUCKET"], args["TRIGGER_KEY"])
        # Registrar en ObjectTracking solo despues de que la copia termino
        registrar_en_object_tracking(writer, reglas, args["PAQUETE_ID"], claves_salida)
    except Exception as e:
        print(f"Error in pipeline: {e}")
        raise


if __name__ == "__main__":
    pipeline()
