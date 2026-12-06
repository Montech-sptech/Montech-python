import csv
import os
import re
from io import StringIO
from urllib.parse import unquote_plus

import boto3


s3 = boto3.client("s3")

VALORES_NULOS = {"", "null", "none", "nan", "n/a", "na", "nil"}
PADRAO_ARQUIVO_BRONZE = re.compile(r"^awsCusto_(\d{4}-\d{2})-financeiro\.csv$", re.IGNORECASE)


def valor_invalido(valor: str | None) -> bool:
    if valor is None:
        return True
    return valor.strip().lower() in VALORES_NULOS


def _parse_financeiro_key(key: str, prefixo_bronze: str) -> tuple[str, str, str] | None:
    partes = [p for p in key.split("/") if p]
    prefixo_partes = [p for p in prefixo_bronze.split("/") if p]

    if len(partes) < len(prefixo_partes) + 4:
        return None

    if partes[: len(prefixo_partes)] != prefixo_partes:
        return None

    idx = len(prefixo_partes)
    if partes[idx + 2] != "financeiro":
        return None
    if not key.lower().endswith(".csv"):
        return None

    id_empresa = partes[idx]
    id_aeroporto = partes[idx + 1]
    nome_arquivo = partes[-1]
    if PADRAO_ARQUIVO_BRONZE.match(nome_arquivo) is None:
        return None
    return id_empresa, id_aeroporto, nome_arquivo


def _silver_key(id_empresa: str, id_aeroporto: str, nome_arquivo_bronze: str, prefixo_silver: str) -> str:
    match = PADRAO_ARQUIVO_BRONZE.match(nome_arquivo_bronze)
    if match is None:
        raise ValueError(f"Nome de arquivo financeiro invalido: {nome_arquivo_bronze}")

    mes_ref = match.group(1)
    nome_silver = f"awsCustoDiario_{mes_ref}-financeiro.csv"
    return f"{prefixo_silver}/{id_empresa}/{id_aeroporto}/financeiro/{nome_silver}"


def _read_csv_bytes(conteudo: bytes) -> tuple[list[str], list[dict[str, str]]]:
    texto = conteudo.decode("utf-8")
    leitor = csv.DictReader(StringIO(texto), delimiter=";")
    colunas = leitor.fieldnames or []
    linhas = [{coluna: str(linha.get(coluna, "")) for coluna in colunas} for linha in leitor] if colunas else []
    return colunas, linhas


def _to_csv_bytes(colunas: list[str], linhas: list[dict[str, str]]) -> bytes:
    saida = StringIO()
    writer = csv.DictWriter(saida, fieldnames=colunas, delimiter=";")
    writer.writeheader()
    writer.writerows(linhas)
    return saida.getvalue().encode("utf-8")


def _dedupe_key(linha: dict[str, str]) -> tuple[str, str]:
    return (linha.get("timestamp_utc", ""), linha.get("service", ""))


def lambda_handler(event, context):
    bucket_env = os.environ["NOME_BUCKET"]
    prefixo_bronze = os.environ.get("PREFIXO_BRONZE", "01-bronze").strip("/")
    prefixo_silver = os.environ.get("PREFIXO_SILVER", "02-silver").strip("/")

    results = []
    for record in event.get("Records", []):
        if record.get("eventSource") != "aws:s3" or not record.get("eventName", "").startswith("ObjectCreated:"):
            continue

        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        if bucket != bucket_env:
            raise ValueError("Bucket mismatch")

        parsed = _parse_financeiro_key(key, prefixo_bronze)
        if parsed is None:
            continue

        id_empresa, id_aeroporto, nome_arquivo = parsed
        silver_key = _silver_key(id_empresa, id_aeroporto, nome_arquivo, prefixo_silver)

        bronze_obj = s3.get_object(Bucket=bucket, Key=key)
        colunas, linhas_bronze = _read_csv_bytes(bronze_obj["Body"].read())
        if not colunas:
            results.append({"bronze": key, "silver": silver_key, "status": "sem_cabecalho"})
            continue

        linhas_validas = []
        for linha in linhas_bronze:
            if any(valor_invalido(linha.get(col)) for col in colunas):
                continue
            linhas_validas.append(linha)

        linhas_existentes = []
        try:
            silver_obj = s3.get_object(Bucket=bucket, Key=silver_key)
        except Exception:
            linhas_existentes = []
        else:
            colunas_existentes, linhas_existentes = _read_csv_bytes(silver_obj["Body"].read())
            if colunas_existentes:
                colunas = colunas_existentes

        chaves_existentes = {_dedupe_key(linha) for linha in linhas_existentes}
        novas_linhas = [linha for linha in linhas_validas if _dedupe_key(linha) not in chaves_existentes]

        if not novas_linhas:
            results.append({"bronze": key, "silver": silver_key, "status": "sem_novas_linhas"})
            continue

        linhas_saida = linhas_existentes + novas_linhas
        s3.put_object(
            Bucket=bucket,
            Key=silver_key,
            Body=_to_csv_bytes(colunas, linhas_saida),
            ContentType="text/csv",
        )

        results.append(
            {
                "bronze": key,
                "silver": silver_key,
                "novas_linhas": len(novas_linhas),
                "total_silver": len(linhas_saida),
            }
        )

    return {"processed": len(results), "details": results}
