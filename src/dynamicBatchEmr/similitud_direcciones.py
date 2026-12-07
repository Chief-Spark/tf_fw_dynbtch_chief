"""Similitud de la direccion estandarizada del cliente contra las 3 direcciones de Reconocer.

Modulo de ``estandarizar_direcciones.py`` (llega al job por ``--py-files``). Solo arma expresiones
de columna de Spark: devuelve ``coincidencia_direccion`` (0 a 1) y ``posicion_direccion`` (1 a 3).
"""

from pyspark.sql import functions as F

POSICIONES_RECONOCER = (1, 2, 3)
COLUMNAS_RECONOCER = [f"direccion_reconocer_{n}" for n in POSICIONES_RECONOCER]

CON_TILDE = "ÁÉÍÓÚÀÈÌÒÙÄËÏÖÜÂÊÎÔÛÑ"
SIN_TILDE = "AEIOUAEIOUAEIOUAEIOUN"


def normalizar(columna):
    """Mayusculas, sin tildes, solo letras y digitos, espacios simples. Vacio => nulo."""
    texto = F.translate(F.upper(F.trim(columna)), CON_TILDE, SIN_TILDE)
    texto = F.regexp_replace(texto, "[^A-Z0-9]+", " ")
    texto = F.trim(F.regexp_replace(texto, " +", " "))
    return F.when(texto != "", texto)


def sin_municipio(direccion, municipio):
    # contactstandardized termina en el municipio ("CARRERA 7C 6 60 SIBATE"); Reconocer guarda solo la direccion.
    sufijo = F.concat(F.lit(" "), municipio)
    return F.when(
        municipio.isNotNull() & direccion.endswith(sufijo),
        direccion.substr(F.lit(1), F.length(direccion) - F.length(sufijo)),
    ).otherwise(direccion)


def similitud(cliente, reconocer):
    """1 - levenshtein / longitud mayor, entre 0 y 1. Nula si falta alguno de los dos lados."""
    return F.when(
        cliente.isNotNull() & reconocer.isNotNull(),
        F.round(
            F.lit(1.0) - F.levenshtein(cliente, reconocer) / F.greatest(F.length(cliente), F.length(reconocer)),
            4,
        ),
    )


def calcular_coincidencia(df):
    df = df.withColumn(
        "_cliente", normalizar(F.coalesce(F.col("contactstandardized"), F.col("_direccion")))
    ).withColumn("_municipio", normalizar(F.col("standardizedmunicipality")))
    df = df.withColumn("_cliente", sin_municipio(F.col("_cliente"), F.col("_municipio")))
    for n in POSICIONES_RECONOCER:
        df = df.withColumn(f"_sim_{n}", similitud(F.col("_cliente"), normalizar(F.col(f"direccion_reconocer_{n}"))))
    similitudes = [F.col(f"_sim_{n}") for n in POSICIONES_RECONOCER]
    # greatest ignora nulos; con empate gana la posicion mas baja.
    df = df.withColumn("coincidencia_direccion", F.greatest(*similitudes))
    posicion = F.lit(None).cast("int")
    for n in reversed(POSICIONES_RECONOCER):
        posicion = F.when(F.col(f"_sim_{n}") == F.col("coincidencia_direccion"), F.lit(n)).otherwise(posicion)
    return df.withColumn("posicion_direccion", posicion).select(
        "id_registro",
        "persona_id",
        "contactstandardized",
        "contactstandardizedscore",
        "standardizedmunicipality",
        "standardizeddepartment",
        "standardizeddanecode",
        "coincidencia_direccion",
        "posicion_direccion",
    )
