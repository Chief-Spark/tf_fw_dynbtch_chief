"""
Job de PRUEBA que falla las primeras N veces y luego funciona. Opcional: sirve para probar
que un reintento exitoso deja el flujo continuando (prueba C7) y que cada intento queda en
DynamoDB.

Lleva la cuenta con un objeto en S3 (el execution role ya escribe en este bucket).

Argumentos:
  argv[1] = cuantas veces fallar antes de funcionar (por defecto 2)
  argv[2] = llave unica del contador, p. ej. "{package_id}" (por defecto "default")

IMPORTANTE: usar una llave distinta en cada corrida; si no, el contador de la corrida
anterior ya esta en N y el job funciona de inmediato.

Subir a: s3://dev-647096294147-rcncr-ws5-emrserverless/flaky_job.py
"""
import sys

import boto3
from botocore.exceptions import ClientError
from pyspark.sql import SparkSession

BUCKET = "dev-647096294147-rcncr-ws5-emrserverless"
PREFIX = "emr-serverless/test-state/"


def main():
    fail_times = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    run_key = sys.argv[2] if len(sys.argv) > 2 else "default"
    key = "{}{}.count".format(PREFIX, run_key)

    s3 = boto3.client("s3")
    try:
        done = int(s3.get_object(Bucket=BUCKET, Key=key)["Body"].read().decode())
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in ("NoSuchKey", "404"):
            raise
        done = 0

    spark = SparkSession.builder.appName("rcncr-ws5-flaky-job").getOrCreate()
    if done < fail_times:
        s3.put_object(Bucket=BUCKET, Key=key, Body=str(done + 1).encode())
        spark.stop()
        raise RuntimeError(
            "[FLAKY JOB] fallo {} de {} (llave {})".format(done + 1, fail_times, run_key)
        )

    print("[FLAKY JOB] funciono tras {} fallos previos".format(done))
    spark.stop()


if __name__ == "__main__":
    main()
