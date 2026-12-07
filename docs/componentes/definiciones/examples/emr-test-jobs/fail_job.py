"""
Job de PRUEBA que siempre falla. Sirve para ejercitar los reintentos del paso EMR.

Subir a un bucket que el execution role pueda leer (en develop:
s3://dev-647096294147-rcncr-ws5-emrserverless/fail_job.py) y apuntar `entry_point` a el.
Resultado esperado en EMR: job run FAILED con la excepcion de abajo en el stderr del driver.
"""
import sys

from pyspark.sql import SparkSession


def main():
    spark = SparkSession.builder.appName("rcncr-ws5-fail-job").getOrCreate()
    print("[FAIL JOB] argumentos recibidos: {}".format(sys.argv[1:]))
    spark.stop()
    raise RuntimeError("[FAIL JOB] fallo deliberado para probar reintentos")


if __name__ == "__main__":
    main()
