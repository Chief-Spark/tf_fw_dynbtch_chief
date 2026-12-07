"""
Publicacion de la salida del alistamiento en el bucket de resultados (``OUTPUT_BASE_PREFIX``).

Publica un ``<base>_<PPxxxxxxxxxx>.xlsx`` o, si alguna salida no cabe en una hoja del libro, los
CSV en ``<base>_<PPxxxxxxxxxx>/<hoja>.csv``. Los CSV intermedios y las partes del UNLOAD se borran
solo despues de publicar, para poder reintentar el job si la conversion falla.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from capacidad_excel import nombres_hojas, salidas_sobre_capacidad
from excel_output import generar_excel
from output_s3_utils import (
    delete_file,
    delete_source_files,
    excel_staging_key,
    get_sorted_files_from_folder,
    validate_existing_file,
)


@dataclass(frozen=True)
class Rutas:
    s3: Any
    bucket_resultado: str
    bucket_fuente: str
    prefijo_base: str


def _existe(rutas: Rutas, clave: str) -> bool:
    try:
        rutas.s3.head_object(Bucket=rutas.bucket_resultado, Key=clave)
        return True
    except Exception:
        return False


def localizar_csv_intermedios(rutas: Rutas, plan) -> Dict[str, Optional[str]]:
    """Clave del CSV concatenado por output_merge para cada OUTn; None si la carpeta no tenia archivos."""
    claves: Dict[str, Optional[str]] = {}
    for salida, folder_path in plan.carpetas.items():
        clave = excel_staging_key(rutas.prefijo_base, folder_path)
        claves[salida] = clave if _existe(rutas, clave) else None
        if claves[salida] is None:
            print(f"WARNING: no existe el CSV intermedio de {salida}: s3://{rutas.bucket_resultado}/{clave}")
    return claves


def _borrar_intermedios(rutas: Rutas, plan, claves_csv: Dict[str, Optional[str]]) -> None:
    for clave in claves_csv.values():
        if clave:
            delete_file(rutas.s3, rutas.bucket_resultado, clave)
    for folder_path in plan.carpetas.values():
        partes = get_sorted_files_from_folder(rutas.s3, rutas.bucket_fuente, folder_path)
        delete_source_files(rutas.s3, rutas.bucket_fuente, partes)


def _publicar_excel(rutas: Rutas, plan, claves_csv: Dict[str, Optional[str]]) -> List[str]:
    xlsx_key = f"{rutas.prefijo_base}/{plan.nombre_xlsx}"
    if validate_existing_file(rutas.s3, rutas.bucket_resultado, xlsx_key):
        delete_file(rutas.s3, rutas.bucket_resultado, xlsx_key)
    generar_excel(rutas.s3, rutas.bucket_resultado, plan, claves_csv, xlsx_key)
    print(f"Excel published: s3://{rutas.bucket_resultado}/{xlsx_key}")
    return [xlsx_key]


def _publicar_csv(rutas: Rutas, plan, claves_csv: Dict[str, Optional[str]]) -> List[str]:
    """Una salida sin archivos se publica vacia para que siempre se entreguen todas."""
    carpeta = plan.nombre_xlsx.rsplit(".", 1)[0]
    publicadas = []
    for salida, nombre_hoja in nombres_hojas(plan).items():
        clave_csv = f"{rutas.prefijo_base}/{carpeta}/{nombre_hoja}.csv"
        origen = claves_csv.get(salida)
        if origen:
            rutas.s3.copy({"Bucket": rutas.bucket_resultado, "Key": origen}, rutas.bucket_resultado, clave_csv)
        else:
            print(f"WARNING: {salida} sin archivos; se publica {nombre_hoja}.csv vacio")
            rutas.s3.put_object(Bucket=rutas.bucket_resultado, Key=clave_csv, Body=b"")
        print(f"CSV published: s3://{rutas.bucket_resultado}/{clave_csv}")
        publicadas.append(clave_csv)
    return publicadas


def publicar_salida(rutas: Rutas, plan) -> Tuple[List[str], bool]:
    """Publica el .xlsx (o los CSV si no caben). Devuelve las claves publicadas y si son CSV."""
    claves_csv = localizar_csv_intermedios(rutas, plan)
    excedidas = salidas_sobre_capacidad(rutas.s3, rutas.bucket_resultado, claves_csv)
    if excedidas:
        print(f"\n===== Building CSV output: {excedidas} exceed the Excel sheet limit; no .xlsx is generated =====")
        claves_salida = _publicar_csv(rutas, plan, claves_csv)
    else:
        print("\n===== Building Excel output =====")
        claves_salida = _publicar_excel(rutas, plan, claves_csv)
    _borrar_intermedios(rutas, plan, claves_csv)
    return claves_salida, bool(excedidas)
