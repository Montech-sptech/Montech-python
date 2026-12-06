import calendar
import csv
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from io import StringIO
from urllib.parse import unquote_plus

import boto3

from GerarFinanceiro.etl_financeiroSilverToGold import (
    SERVICOS,
    construir_json_aeroporto_mes,
    obter_cotacao_usd_brl_awesomeapi,
    para_float_positivo, 
    parse_timestamp_utc,
)


s3 = boto3.client("s3")
PADRAO_ARQUIVO_SILVER = re.compile(r"^awsCustoDiario_(\d{4}-\d{2})-financeiro\.csv$", re.IGNORECASE)


def _parse_silver_key(key: str, prefixo_silver: str) -> tuple[int, int, int, int] | None:
    partes = key.split("/")
    if len(partes) < 6:
        return None
    if partes[0] != prefixo_silver:
        return None
    if partes[3] != "financeiro":
        return None
    nome_arquivo = partes[-1]
    match = PADRAO_ARQUIVO_SILVER.match(nome_arquivo)
    if match is None:
        return None

    try:
        id_empresa = int(partes[1])
        id_aeroporto = int(partes[2])
    except ValueError:
        return None

    mes_ref = match.group(1)
    try:
        ano = int(mes_ref[:4])
        mes = int(mes_ref[5:7])
    except (ValueError, IndexError):
        return None

    if not (1 <= mes <= 12):
        return None

    return id_empresa, id_aeroporto, ano, mes


def _silver_key(prefixo_silver: str, id_empresa: int, id_aeroporto: int, ano: int, mes: int) -> str:
    return f"{prefixo_silver}/{id_empresa}/{id_aeroporto}/financeiro/awsCustoDiario_{ano:04d}-{mes:02d}-financeiro.csv"


def _gold_key(prefixo_gold: str, id_empresa: int, id_aeroporto: int, ano: int, mes: int) -> str:
    return f"{prefixo_gold}/financeiro/{id_empresa}/{id_aeroporto}/{ano:04d}-{mes:02d}.json"


def _mes_anterior(ano: int, mes: int) -> tuple[int, int]:
    if mes == 1:
        return ano - 1, 12
    return ano, mes - 1


def _parse_csv_bytes(conteudo: bytes):
    texto = conteudo.decode("utf-8")
    return csv.DictReader(StringIO(texto), delimiter=";")


def _carregar_mes_silver(
    bucket: str,
    prefixo_silver: str,
    id_empresa: int,
    id_aeroporto: int,
    ano: int,
    mes: int,
) -> tuple[dict[tuple[int, int, int, int, int], dict[str, float]], dict[tuple[int, int], dict[str, str]]]:
    aws_por_dia_aeroporto: dict[tuple[int, int, int, int, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    metadados_aeroporto: dict[tuple[int, int], dict[str, str]] = {}

    key = _silver_key(prefixo_silver, id_empresa, id_aeroporto, ano, mes)
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
    except Exception:
        return aws_por_dia_aeroporto, metadados_aeroporto

    leitor = _parse_csv_bytes(obj["Body"].read())
    for linha in leitor:
        ts = parse_timestamp_utc(linha.get("timestamp_utc"))
        if not ts:
            continue

        service = (linha.get("service") or "").strip()
        if service not in SERVICOS:
            continue

        custo = para_float_positivo(linha.get("aws_cost_usd"))
        if custo is None:
            continue

        chave_aeroporto = (id_empresa, id_aeroporto)
        chave_dia_aeroporto = (id_empresa, id_aeroporto, ts.year, ts.month, ts.day)
        metadados_aeroporto[chave_aeroporto] = {
            "codigoAeroporto": (linha.get("codigoAeroporto") or "").strip(),
        }
        aws_por_dia_aeroporto[chave_dia_aeroporto][service] += custo

    return aws_por_dia_aeroporto, metadados_aeroporto


def _merge_aws_maps(
    base: dict[tuple[int, int, int, int, int], dict[str, float]],
    extra: dict[tuple[int, int, int, int, int], dict[str, float]],
) -> dict[tuple[int, int, int, int, int], dict[str, float]]:
    out: dict[tuple[int, int, int, int, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for chave, mapa in base.items():
        for service, valor in mapa.items():
            out[chave][service] += valor
    for chave, mapa in extra.items():
        for service, valor in mapa.items():
            out[chave][service] += valor
    return out


def lambda_handler(event, context):
    bucket_env = os.environ["NOME_BUCKET"]
    prefixo_silver = os.environ.get("PREFIXO_SILVER", "02-silver").strip("/")
    prefixo_gold = os.environ.get("PREFIXO_GOLD", "03-gold").strip("/")

    usd_brl_fallback = float(os.environ.get("USD_BRL_FALLBACK", "5.40"))
    usd_brl = obter_cotacao_usd_brl_awesomeapi(usd_brl_fallback)

    results = []
    for record in event.get("Records", []):
        if record.get("eventSource") != "aws:s3" or not record.get("eventName", "").startswith("ObjectCreated:"):
            continue

        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        if bucket != bucket_env:
            raise ValueError("Bucket mismatch")

        parsed = _parse_silver_key(key, prefixo_silver)
        if parsed is None:
            continue

        id_empresa, id_aeroporto, ano, mes = parsed
        ano_ant, mes_ant = _mes_anterior(ano, mes)

        aws_mes_atual, meta_atual = _carregar_mes_silver(
            bucket=bucket,
            prefixo_silver=prefixo_silver,
            id_empresa=id_empresa,
            id_aeroporto=id_aeroporto,
            ano=ano,
            mes=mes,
        )
        aws_mes_anterior, meta_ant = _carregar_mes_silver(
            bucket=bucket,
            prefixo_silver=prefixo_silver,
            id_empresa=id_empresa,
            id_aeroporto=id_aeroporto,
            ano=ano_ant,
            mes=mes_ant,
        )

        aws_por_dia = _merge_aws_maps(aws_mes_anterior, aws_mes_atual)
        metadados = {**meta_ant, **meta_atual}

        primeiro_mes = (ano_ant, mes_ant) if aws_mes_anterior else (ano, mes)
        json_gold = construir_json_aeroporto_mes(
            id_empresa=id_empresa,
            id_aeroporto=id_aeroporto,
            ano=ano,
            mes=mes,
            aws_por_dia_aeroporto=aws_por_dia,
            metadados_aeroporto=metadados,
            usd_brl=usd_brl,
            orcamento_por_aeroporto_brl={},
            orcamento_total_mensal_usd=0.0,
            primeiro_mes=primeiro_mes,
            qtd_aeroportos_ativos=1,
        )

        for chave in (
            "orcamento_mensal_brl",
            "orcamento_consumido_pct",
            "projecao_consumo_pct",
            "folga_projetada_brl",
        ):
            json_gold.pop(chave, None)

        gold_key = _gold_key(prefixo_gold, id_empresa, id_aeroporto, ano, mes)
        s3.put_object(
            Bucket=bucket,
            Key=gold_key,
            Body=json.dumps(json_gold, ensure_ascii=False, indent=2).encode("utf-8"),
            ContentType="application/json; charset=utf-8",
        )

        results.append({"silver": key, "gold": gold_key})

    return {"processed": len(results), "details": results}
