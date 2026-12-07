"""
Helpers de S3 compartidos por los jobs Glue ``output_merge.py`` y ``alistamiento.py``.

Se despliega junto a ``object_tracking_writer.py`` con ``--extra-py-files``. No lee argumentos
del job ni crea clientes al importarse, por lo que se puede probar en local. Todas las
funciones reciben el cliente S3 y los nombres de bucket/clave como parametros.

Contiene lo comun a ambos jobs: listado/borrado de partes del UNLOAD, copia al destino final
con SSE-KMS (``KMS_DESTINO``) y el contrato del prefijo intermedio del modo Excel.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any, Dict, List

if TYPE_CHECKING:
    from botocore.client import BaseClient

KMS_ARN_PATTERN = re.compile(
    r"^arn:aws:kms:[a-z0-9-]+:\d{12}:(?:key/[0-9a-fA-F-]+|alias/.+)$"
)

# Modo Excel (formato: xlsx): output_merge concatena las salidas OUT1/OUT2/OUT99 como CSV en
# este prefijo (hermano de OUTPUT_BASE_PREFIX, igual que "_resumen") para que no se listen,
# copien ni registren como salidas; alistamiento los convierte despues en un unico .xlsx.
EXCEL_STAGING_SUFFIX = "_excel"
EXCEL_STAGING_EXTENSION = "csv"


def excel_staging_prefix(output_base_prefix: str) -> str:
    """Prefijo intermedio donde output_merge deja los CSV concatenados del modo Excel."""
    return f"{output_base_prefix}{EXCEL_STAGING_SUFFIX}"


def excel_staging_key(output_base_prefix: str, folder_path: str) -> str:
    """Clave del CSV concatenado de una carpeta (la misma que devuelve ``process_folder``)."""
    folder_name = folder_path.rstrip("/").split("/")[-1]
    return f"{excel_staging_prefix(output_base_prefix)}/{folder_name}.{EXCEL_STAGING_EXTENSION}"


def resolve_destination_kms_key(rules: List[Dict[str, Any]], producto: str) -> str:
    """Reads KMS_DESTINO from the first OUT rule in Business_Table."""
    kms_key = str(rules[0].get("KMS_DESTINO", "") or "").strip()
    if not kms_key:
        raise ValueError(
            f"No KMS_DESTINO in Business_Table OUT rules for NOMBRE_PRODUCTO={producto}"
        )
    if not KMS_ARN_PATTERN.match(kms_key):
        raise ValueError(
            f"KMS_DESTINO invalido en Business_Table para NOMBRE_PRODUCTO={producto}: {kms_key}"
        )
    return kms_key


def apply_sse_kms(request_args: dict, kms_key_arn: str) -> dict:
    """Sets SSE-KMS on a Put/Copy/Multipart request so the dest object is reciphered."""
    if kms_key_arn:
        request_args["ServerSideEncryption"] = "aws:kms"
        request_args["SSEKMSKeyId"] = kms_key_arn
    return request_args


def validate_existing_file(s3: BaseClient, bucket: str, key: str) -> bool:
    """
    Checks if a file already exists in the S3 bucket.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        bucket (str): S3 bucket name.
        key (str): S3 object key.

    Returns:
        bool: True if the file exists, False otherwise.
    """
    try:
        s3.head_object(Bucket=bucket, Key=key)
        print(f"File already exists: s3://{bucket}/{key}")
        return True
    except Exception:
        return False


def delete_file(s3: BaseClient, bucket: str, key: str) -> None:
    """
    Deletes a file from the S3 bucket.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        bucket (str): S3 bucket name.
        key (str): S3 object key.
    """
    try:
        s3.delete_object(Bucket=bucket, Key=key)
        print(f"Deleted file: s3://{bucket}/{key}")
    except Exception as e:
        print(f"Error deleting file s3://{bucket}/{key}: {e}")


def extract_slice_and_part(filename: str) -> tuple[int, int]:
    """
    Extract slice number and part number from Redshift UNLOAD filenames.

    Examples:
    - PP0810out010000_part_00 → (0, 0)  # slice 0000, part 00
    - PP0810out010001_part_00 → (1, 0)  # slice 0001, part 00
    - PP0810out010002_part_02 → (2, 2)  # slice 0002, part 02

    Args:
        filename (str): Filename from Redshift UNLOAD

    Returns:
        tuple[int, int]: (slice_number, part_number) for sorting

    Raises:
        ValueError: If filename doesn't match expected pattern
    """
    pattern = r"(\d{4})_part_(\d+)"
    match = re.search(pattern, filename)

    if not match:
        # Return high values to sort unrecognized files at the end
        return (999999, 999999)

    slice_number = int(match.group(1))
    part_number = int(match.group(2))

    return (slice_number, part_number)


def get_sorted_files_from_folder(
    s3: BaseClient, bucket: str, folder_prefix: str
) -> List[Dict[str, Any]]:
    """
    Lists all files from S3 folder and sorts by slice number, then part number.

    Sorting criteria:
    1. Primary: slice number (ascending)
    2. Secondary: part number (ascending)

    Args:
        s3 (BaseClient): Boto3 S3 client
        bucket (str): S3 bucket name
        folder_prefix (str): S3 folder prefix

    Returns:
        List[Dict[str, Any]]: Sorted file metadata with sequence info
    """
    files = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=folder_prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]

            # Skip directories and the prefix itself
            if key.endswith("/") or key == folder_prefix:
                continue

            filename = key.split("/")[-1]
            slice_num, part_num = extract_slice_and_part(filename)

            files.append(
                {
                    "key": key,
                    "size": obj["Size"],
                    "slice_number": slice_num,
                    "part_number": part_num,
                    "filename": filename,
                }
            )

    # Sort by slice number first, then part number
    sorted_files = sorted(files, key=lambda x: (x["slice_number"], x["part_number"]))

    return sorted_files


def delete_source_files(
    s3: BaseClient, bucket: str, files: List[Dict[str, Any]]
) -> None:
    """
    Deletes the source files after successful concatenation.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        bucket (str): S3 bucket name.
        files (List[Dict[str, Any]]): List of file metadata to delete.
    """
    for file_info in files:
        key = file_info["key"]
        delete_file(s3, bucket, key)


def get_file_size(s3: BaseClient, bucket: str, key: str) -> int:
    """
    Gets the size of a file in S3.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        bucket (str): S3 bucket name.
        key (str): S3 object key.

    Returns:
        int: Size of the file in bytes.
    """
    try:
        response = s3.head_object(Bucket=bucket, Key=key)
        return response['ContentLength']
    except Exception as e:
        print(f"Error getting file size for s3://{bucket}/{key}: {e}")
        raise


def multipart_copy_large_file(
    s3: BaseClient,
    source_bucket: str,
    source_key: str,
    destination_bucket: str,
    destination_key: str,
    file_size: int,
    kms_key_arn: str,
) -> None:
    """
    Copies a large file (>5GB) using multipart copy.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        source_bucket (str): Source bucket name.
        source_key (str): Source object key.
        destination_bucket (str): Destination bucket name.
        destination_key (str): Destination object key.
        file_size (int): Size of the file in bytes.
        kms_key_arn (str): Destination CMK ARN from Business_Table KMS_DESTINO.
    """
    # Part size: 100MB minimum, but calculate optimal size to avoid >10k parts
    min_part_size = 100 * 1024 * 1024  # 100MB
    max_parts = 9500
    
    # Calculate optimal part size
    calculated_part_size = math.ceil(file_size / max_parts)
    part_size = max(min_part_size, calculated_part_size)
    
    # Round up to nearest MB for cleaner parts
    part_size = math.ceil(part_size / (1024 * 1024)) * (1024 * 1024)
    
    print(f"Using multipart copy with part size: {part_size / 1024 / 1024:.2f} MB")
    print(f"Total file size: {file_size / 1024 / 1024 / 1024:.2f} GB")
    
    # Initialize multipart upload
    upload_args = {
        'Bucket': destination_bucket,
        'Key': destination_key,
    }
    apply_sse_kms(upload_args, kms_key_arn)

    mpu = s3.create_multipart_upload(**upload_args)
    upload_id = mpu['UploadId']
    parts = []
    
    try:
        # Copy parts
        part_number = 1
        bytes_copied = 0
        
        while bytes_copied < file_size:
            # Calculate byte range for this part
            start_byte = bytes_copied
            end_byte = min(bytes_copied + part_size - 1, file_size - 1)
            
            copy_source_range = f"bytes={start_byte}-{end_byte}"
            
            print(f"Copying part {part_number}: bytes {start_byte}-{end_byte}")
            
            resp = s3.upload_part_copy(
                Bucket=destination_bucket,
                Key=destination_key,
                PartNumber=part_number,
                UploadId=upload_id,
                CopySource={'Bucket': source_bucket, 'Key': source_key},
                CopySourceRange=copy_source_range,
            )
            
            parts.append({
                'PartNumber': part_number,
                'ETag': resp['CopyPartResult']['ETag']
            })
            
            bytes_copied += (end_byte - start_byte + 1)
            part_number += 1
        
        # Complete multipart upload
        s3.complete_multipart_upload(
            Bucket=destination_bucket,
            Key=destination_key,
            UploadId=upload_id,
            MultipartUpload={'Parts': parts},
        )
        
        print(f"Successfully completed multipart copy with {len(parts)} parts")
        
    except Exception as e:
        # Abort multipart upload on error
        print(f"Error during multipart copy, aborting: {e}")
        s3.abort_multipart_upload(
            Bucket=destination_bucket,
            Key=destination_key,
            UploadId=upload_id
        )
        raise


def copy_to_final_destination(
    s3: BaseClient,
    source_bucket: str,
    destination_bucket: str,
    destination_prefix: str,
    files_to_copy: List[str],
    kms_key_arn: str,
) -> None:
    """
    Copies all generated files to a final destination bucket and path.

    Args:
        s3 (BaseClient): Boto3 S3 client.
        source_bucket (str): Source bucket where files currently exist.
        destination_bucket (str): Final destination bucket.
        destination_prefix (str): Prefix path in the destination bucket.
        files_to_copy (List[str]): List of S3 keys to copy.
        kms_key_arn (str): Destination CMK ARN from Business_Table KMS_DESTINO.
    """
    print(f"\n===== Copying {len(files_to_copy)} files to final destination =====")
    print(f"Destination: s3://{destination_bucket}/{destination_prefix}")
    print(f"KMS_DESTINO: {kms_key_arn}")

    # S3 copy_object limit is 5GB
    max_copy_object_size = 5 * 1024 * 1024 * 1024  # 5GB in bytes

    for source_key in files_to_copy:
        # Extract filename from the source key
        filename = source_key.split("/")[-1]
        destination_key = f"{destination_prefix}/{filename}".strip("/")

        try:
            # Get file size to determine copy method
            file_size = get_file_size(s3, source_bucket, source_key)
            file_size_gb = file_size / 1024 / 1024 / 1024
            
            print(f"\nProcessing: {filename} ({file_size_gb:.2f} GB)")
            
            if file_size >= max_copy_object_size:
                # Use multipart copy for large files
                print(f"File size ({file_size_gb:.2f} GB) exceeds 5GB limit, using multipart copy")
                multipart_copy_large_file(
                    s3,
                    source_bucket,
                    source_key,
                    destination_bucket,
                    destination_key,
                    file_size,
                    kms_key_arn,
                )
            else:
                # Use simple copy for files <5GB
                print(f"Using simple copy for file <5GB")
                copy_args = {
                    'CopySource': {"Bucket": source_bucket, "Key": source_key},
                    'Bucket': destination_bucket,
                    'Key': destination_key,
                }
                apply_sse_kms(copy_args, kms_key_arn)
                s3.copy_object(**copy_args)
            
            print(
                f"✓ Copied: s3://{source_bucket}/{source_key} -> s3://{destination_bucket}/{destination_key}"
            )
        except Exception as e:
            print(
                f"✗ Error copying file s3://{source_bucket}/{source_key} to s3://{destination_bucket}/{destination_key}: {e}"
            )
            raise

    print(f"\n✓ Successfully copied all {len(files_to_copy)} files to final destination")


def copy_trigger_artifacts_to_final_destination(
    s3: BaseClient,
    trigger_bucket: str,
    trigger_key: str,
    destination_bucket: str,
    destination_prefix: str = "",
    kms_key_arn: str = "",
) -> None:
    """
    Copies PESVNO trigger artifacts (.val and companion .inc) to the final destination bucket.
    Copies only the raw filenames (no folder paths).
    This is executed at the end of the Glue job so it only happens on successful batches.
    Supports large files using multipart copy if needed.
    """
    if not destination_bucket:
        return

    base_name = trigger_key.rsplit(".", 1)[0]
    candidates = [trigger_key, f"{base_name}.inc"]
    max_copy_object_size = 5 * 1024 * 1024 * 1024  # 5GB

    print("\n===== Publishing trigger artifacts (.val/.inc) to final destination =====")
    for key in candidates:
        filename = key.split("/")[-1]
        dest_key = f"{destination_prefix}/{filename}".strip("/") if destination_prefix else filename
        try:
            # Check if file exists
            response = s3.head_object(Bucket=trigger_bucket, Key=key)
            file_size = response['ContentLength']
        except Exception:
            print(f"Trigger artifact not found, skipping: s3://{trigger_bucket}/{key}")
            continue

        try:
            if file_size >= max_copy_object_size:
                # Use multipart copy for large files (unlikely for .val/.inc but just in case)
                print(f"Using multipart copy for large trigger file ({file_size / 1024 / 1024 / 1024:.2f} GB)")
                multipart_copy_large_file(
                    s3,
                    trigger_bucket,
                    key,
                    destination_bucket,
                    dest_key,
                    file_size,
                    kms_key_arn,
                )
            else:
                # Use simple copy
                copy_args = {
                    'CopySource': {"Bucket": trigger_bucket, "Key": key},
                    'Bucket': destination_bucket,
                    'Key': dest_key,
                }
                apply_sse_kms(copy_args, kms_key_arn)
                s3.copy_object(**copy_args)
            
            print(f"✓ Published: s3://{trigger_bucket}/{key} -> s3://{destination_bucket}/{dest_key}")
        except Exception as e:
            print(f"✗ Error publishing trigger artifact {key}: {e}")
            raise
