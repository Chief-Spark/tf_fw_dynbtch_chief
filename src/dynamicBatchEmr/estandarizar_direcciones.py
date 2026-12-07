"""Estandarizacion de direcciones en EMR Serverless (producto Validacion, PP1001000007).

Lee el Parquet que deja bdm_tempo.sp_validacion_cargar_baseentrada en <result-repository>/<entrada>
y escribe en <result-repository>/<salida> una fila por (id_registro, persona_id) con el resultado de
address-standardization-j17 (SimpleAddressProcessor) y la similitud contra las 3 direcciones de
Reconocer de la persona (similitud_direcciones.py, por --py-files).

Argumentos (entry_point_arguments del YAML): --entrada y --salida, prefijos relativos al bucket,
p. ej. emrTemp/PP1001000007/<paquete>/entrada/. El bucket llega por spark_submit_parameters:
--conf spark.reconocer.bucket=<result-repository>.
"""

import argparse
import sys

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import LongType, StringType, StructField, StructType
from pyspark.sql.utils import AnalysisException

from similitud_direcciones import COLUMNAS_RECONOCER, calcular_coincidencia

PROCESADOR = "com.matchory.packages.jpostal.colombia.SimpleAddressProcessor"
METODO = "standardizeRawToLocationJson"

ESQUEMA_ENTRADA = StructType(
    [StructField("id_registro", LongType()), StructField("persona_id", LongType())]
    + [StructField(c, StringType()) for c in ("direccion", "ciudad_direccion", "departamento_direccion")]
    + [StructField(columna, StringType()) for columna in COLUMNAS_RECONOCER]
)

CAMPOS_JSON = ("contactstandardized", "contactstandardizedscore", "standardizedmunicipality",
               "standardizeddepartment", "standardizeddanecode")
ESQUEMA_JSON = StructType([StructField(campo, StringType()) for campo in CAMPOS_JSON])


def ruta_s3(bucket, prefijo):
    return f"s3://{bucket}/{prefijo.strip('/')}/"


def leer_entrada(spark, ruta):
    # Un UNLOAD sin filas puede no dejar archivos o dejar un Parquet sin columnas.
    try:
        df = spark.read.parquet(ruta)
    except AnalysisException as error:
        print(f"Entrada sin archivos en {ruta}: {error}")
        return spark.createDataFrame([], ESQUEMA_ENTRADA)
    if "direccion" not in df.columns:
        print(f"Entrada sin esquema en {ruta}; se procesa como vacia")
        return spark.createDataFrame([], ESQUEMA_ENTRADA)
    columnas = []
    for campo in ESQUEMA_ENTRADA.fields:
        tipo = "bigint" if isinstance(campo.dataType, LongType) else "string"
        valor = F.col(campo.name) if campo.name in df.columns else F.lit(None)
        columnas.append(valor.cast(tipo).alias(campo.name))
    return df.select(*columnas)


def estandarizar(df):
    # El procesador falla con direccion nula (requireNonNull); el municipio admite nombre o codigo DANE.
    validas = df.where(F.col("direccion").isNotNull() & (F.trim(F.col("direccion")) != ""))
    respuesta = F.expr(
        f"java_method('{PROCESADOR}', '{METODO}', direccion, coalesce(ciudad_direccion, ''))"
    )
    json = F.from_json(respuesta, ESQUEMA_JSON)
    campos = [json[campo].alias(campo) for campo in CAMPOS_JSON]
    campos[1] = json["contactstandardizedscore"].cast("double").alias("contactstandardizedscore")
    estandarizadas = validas.select(
        "id_registro", "persona_id", *COLUMNAS_RECONOCER, F.col("direccion").alias("_direccion"), *campos
    )
    return calcular_coincidencia(estandarizadas)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--entrada", required=True)
    parser.add_argument("--salida", required=True)
    args, _ = parser.parse_known_args(argv)

    spark = SparkSession.builder.appName("reconocer-estandarizar-direcciones").getOrCreate()
    bucket = spark.conf.get("spark.reconocer.bucket")
    entrada, salida = ruta_s3(bucket, args.entrada), ruta_s3(bucket, args.salida)
    print(f"Entrada: {entrada} Salida: {salida}")

    df_entrada = leer_entrada(spark, entrada)
    print(f"Filas de entrada: {df_entrada.count()}")
    # overwrite: un reintento del paso EMR reemplaza la salida anterior del mismo paquete.
    estandarizar(df_entrada).write.mode("overwrite").parquet(salida)
    print(f"Salida escrita en {salida}")
    spark.stop()


if __name__ == "__main__":
    main(sys.argv[1:])
