"""
Entrega de la salida publicada: copia al destino de Business_Table con SSE-KMS (``KMS_DESTINO``),
``.val``/``.inc`` si las reglas OUT lo piden y registro de cada archivo en ObjectTracking.
"""

from dataclasses import dataclass
from typing import List

from output_s3_utils import (
    copy_to_final_destination,
    copy_trigger_artifacts_to_final_destination,
    resolve_destination_kms_key,
)


@dataclass(frozen=True)
class ReglasSalida:
    producto: str
    reglas: list
    total_obligatorio: int
    origen: str
    destino: str
    kms: str
    # PRODUCTO / GRUPO en ObjectTracking usan el codigo numerico (p. ej. "678"), no el nombre ("PP0742")
    producto_ot: str

    @classmethod
    def desde_business_table(cls, writer, producto: str) -> "ReglasSalida":
        reglas = writer.get_business_rules_out(producto)
        if not reglas:
            raise ValueError(f"No OUT rules found in Business_Table for NOMBRE_PRODUCTO={producto}")
        kms = resolve_destination_kms_key(reglas, producto)
        print(f"KMS_DESTINO from Business_Table: {kms}")
        return cls(
            producto=producto,
            reglas=reglas,
            total_obligatorio=sum(1 for regla in reglas if regla.get("OBLIGATORIO", "0") != "0"),
            origen=reglas[0].get("ORIGEN", ""),
            destino=reglas[0].get("DESTINO", ""),
            kms=kms,
            producto_ot=str(reglas[0].get("PRODUCTO", "")),
        )

    def destino_bucket_prefijo(self):
        """DESTINO: "bucket-name/prefix" (p. ej. "...-hybrid-transfer-bucket/procesado")."""
        bucket, _, prefijo = self.destino.partition("/")
        return bucket, prefijo

    def pide_val_inc(self) -> bool:
        return any(ext in regla.get("NOMBRE_ARCHIVO", "") for regla in self.reglas for ext in (".val", ".inc"))


def copiar_al_destino(rutas, reglas: ReglasSalida, claves_salida: List[str], en_carpeta: bool,
                      bucket_trigger: str, clave_trigger: str) -> None:
    """Los CSV van en la carpeta <base>_<PPxxxxxxxxxx>/ porque sus nombres se repiten entre lotes."""
    bucket, prefijo = reglas.destino_bucket_prefijo()
    prefijo_salida = f"{prefijo}/{claves_salida[0].split('/')[-2]}".strip("/") if en_carpeta else prefijo
    print(f"\nDynamic destination from Business_Table: s3://{bucket}/{prefijo_salida}")
    copy_to_final_destination(rutas.s3, rutas.bucket_resultado, bucket, prefijo_salida, claves_salida, reglas.kms)
    print("All files copied to final destination successfully")
    if reglas.pide_val_inc():
        copy_trigger_artifacts_to_final_destination(
            rutas.s3, bucket_trigger, clave_trigger, bucket, prefijo, reglas.kms
        )
    else:
        print("\nNo trigger artifacts (.val/.inc) required by Business_Table rules. Skipping.")


def registrar_en_object_tracking(writer, reglas: ReglasSalida, paquete: str, claves_salida: List[str]) -> None:
    """El Excel es UNA sola salida aunque Business_Table tenga una regla OUT por carpeta; sin Excel, una por CSV."""
    total = len(claves_salida)
    if reglas.total_obligatorio != total:
        print(f"WARNING: Business_Table has {reglas.total_obligatorio} OBLIGATORIO OUT rule(s) for "
              f"{reglas.producto}, this run publishes {total}. Using {total} as TOTAL_ESPERADO_SALIDA; "
              f"align the Business_Table rules with the output.")
    print("\n===== Registering files in ObjectTracking =====")
    print(f"Using PRODUCTO={reglas.producto_ot}, NOMBRE_ARCHIVO={paquete}, GRUPO={reglas.producto_ot}")
    for clave in claves_salida:
        file_name = clave.split("/")[-1]
        try:
            nuevo = writer.register_output_file(
                producto=reglas.producto_ot, nombre_archivo=paquete, file_name=file_name,
                origen_salida=reglas.origen, destino_salida=reglas.destino, grupo=reglas.producto_ot,
                total_esperado_salida=total, max_retries=3, is_obligatorio=True,
            )
        except Exception as e:
            print(f"✗ FATAL: Failed to register {file_name} in ObjectTracking after max retries. "
                  f"PRODUCTO={reglas.producto}, NOMBRE_ARCHIVO={paquete}. Error: {e}")
            raise
        print(f"✓ Registered in ObjectTracking: {file_name}" if nuevo
              else f"⊘ File already registered (idempotent): {file_name}")
