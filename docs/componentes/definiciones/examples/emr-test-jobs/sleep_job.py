"""
Job de PRUEBA que se demora. Sirve para ejercitar `timeout_segundos` del paso EMR.

Argumento opcional: argv[1] = segundos a esperar (por defecto 900).
Con `timeout_segundos: 120` se espera que Step Functions corte a los 120 s con States.Timeout,
cancele el job run en EMR y reintente.

Subir a: s3://dev-647096294147-rcncr-ws5-emrserverless/sleep_job.py
"""
import sys
import time

from pyspark.sql import SparkSession


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 900
    spark = SparkSession.builder.appName("rcncr-ws5-sleep-job").getOrCreate()
    print("[SLEEP JOB] durmiendo {} s".format(seconds))
    time.sleep(seconds)
    print("[SLEEP JOB] termino sin ser cortado")
    spark.stop()


if __name__ == "__main__":
    main()
