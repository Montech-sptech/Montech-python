import calendar
import csv
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from io import StringIO
from urllib.error import URLError
from urllib.request import urlopen
from urllib.parse import unquote_plus

import boto3

s3 = boto3.client("s3")
PADRAO_ARQUIVO_SILVER = re.compile(r"^awsCustoDiario_(\d{4}-\d{2})-financeiro\.csv$", re.IGNORECASE)
SERVICOS = {
    "S3",
    "EC2",
    "Lambda-Captura",
    "Lambda-BronzeToSilver",
    "Lambda-SilverToGold",
}
URL_AWESOMEAPI_USDBRL = "https://economia.awesomeapi.com.br/json/last/USD-BRL"


def para_float_positivo(valor: str | None) -> float | None:
    try:
        numero = float((valor or "").strip())
    except (TypeError, ValueError):
        return None
    return numero if numero >= 0 else None


def parse_timestamp_utc(valor: str | None) -> datetime | None:
    if not valor:
        return None
    try:
        return datetime.strptime(valor.strip(), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def obter_cotacao_usd_brl_awesomeapi(fallback: float) -> float:
    try:
        with urlopen(URL_AWESOMEAPI_USDBRL, timeout=10) as resposta:
            payload = json.loads(resposta.read().decode("utf-8"))
        bid = payload.get("USDBRL", {}).get("bid")
        cotacao = float(str(bid))
        if cotacao <= 0:
            raise ValueError("Cotacao invalida")
        return cotacao
    except (URLError, ValueError, json.JSONDecodeError, TimeoutError) as erro:
        print(f"Aviso: falha ao obter cotacao na AwesomeAPI ({erro}). Usando fallback={fallback}.")
        return fallback


def em_brl(valor_usd: float | None, cotacao_usd_brl: float) -> float | None:
    if valor_usd is None:
        return None
    return round(valor_usd * cotacao_usd_brl, 2)


def mes_anterior(ano: int, mes: int) -> tuple[int, int]:
    if mes == 1:
        return ano - 1, 12
    return ano, mes - 1


def acumulado(lista_valores: list[float]) -> list[float]:
    total = 0.0
    saida = []
    for valor in lista_valores:
        total += valor
        saida.append(round(total, 2))
    return saida


def alinhar_mes_anterior(acumulado_anterior: list[float], tamanho: int) -> list[float]:
    if not acumulado_anterior:
        return []
    if len(acumulado_anterior) >= tamanho:
        return acumulado_anterior[:tamanho]
    return acumulado_anterior + [acumulado_anterior[-1]] * (tamanho - len(acumulado_anterior))


def construir_json_aeroporto_mes(
    id_empresa: int,
    id_aeroporto: int,
    ano: int,
    mes: int,
    aws_por_dia_aeroporto: dict[tuple[int, int, int, int, int], dict[str, float]],
    metadados_aeroporto: dict[tuple[int, int], dict[str, str]],
    usd_brl: float,
    primeiro_mes: tuple[int, int],
) -> dict:
    dias_no_mes = calendar.monthrange(ano, mes)[1]

    gasto_diario: list[float] = []
    comp_ec2 = 0.0
    comp_lambda = 0.0
    comp_s3 = 0.0
    dias_com_dados = []

    for dia in range(1, dias_no_mes + 1):
        chave_dia_aeroporto = (id_empresa, id_aeroporto, ano, mes, dia)

        aws_servicos = aws_por_dia_aeroporto.get(chave_dia_aeroporto, {})
        aws_ec2 = aws_servicos.get("EC2", 0.0)
        aws_s3 = aws_servicos.get("S3", 0.0)
        aws_lambda = (
            aws_servicos.get("Lambda-Captura", 0.0)
            + aws_servicos.get("Lambda-BronzeToSilver", 0.0)
            + aws_servicos.get("Lambda-SilverToGold", 0.0)
        )
        aws_dia = aws_ec2 + aws_s3 + aws_lambda

        if aws_dia > 0:
            dias_com_dados.append(dia)

        comp_ec2 += aws_ec2
        comp_s3 += aws_s3
        comp_lambda += aws_lambda
        gasto_diario.append(aws_dia)

    dias_decorridos = max(dias_com_dados) if dias_com_dados else 0
    mes_fechado = dias_decorridos == dias_no_mes
    dias_restantes = max(dias_no_mes - dias_decorridos, 0)

    gasto_mes = round(sum(gasto_diario[:dias_decorridos]), 2) if dias_decorridos > 0 else 0.0
    gasto_medio_diario = round((gasto_mes / dias_decorridos), 2) if dias_decorridos > 0 else 0.0
    projecao_fechamento = gasto_mes if mes_fechado else round(gasto_mes + (gasto_medio_diario * dias_restantes), 2)

    serie_diaria = []
    acumulado_usd = 0.0
    for dia in range(1, dias_decorridos + 1):
        valor = round(gasto_diario[dia - 1], 2)
        acumulado_usd = round(acumulado_usd + valor, 2)
        serie_diaria.append({"dia": dia, "gasto_usd": valor, "acumulado_usd": acumulado_usd})

    if dias_decorridos > 0:
        dia_mais_caro_idx = max(range(dias_decorridos), key=lambda idx: gasto_diario[idx])
        dia_mais_barato_idx = min(range(dias_decorridos), key=lambda idx: gasto_diario[idx])
        dia_mais_caro = {"dia": dia_mais_caro_idx + 1, "valor_usd": round(gasto_diario[dia_mais_caro_idx], 2)}
        dia_mais_barato = {"dia": dia_mais_barato_idx + 1, "valor_usd": round(gasto_diario[dia_mais_barato_idx], 2)}
    else:
        dia_mais_caro = {"dia": 0, "valor_usd": 0.0}
        dia_mais_barato = {"dia": 0, "valor_usd": 0.0}

    ano_ant, mes_ant = mes_anterior(ano, mes)
    dias_no_mes_anterior = calendar.monthrange(ano_ant, mes_ant)[1]
    gasto_diario_ant = []
    for dia in range(1, dias_no_mes_anterior + 1):
        chave_ant_aeroporto = (id_empresa, id_aeroporto, ano_ant, mes_ant, dia)
        aws_ant = aws_por_dia_aeroporto.get(chave_ant_aeroporto, {})
        aws_ant_total = (
            aws_ant.get("EC2", 0.0)
            + aws_ant.get("S3", 0.0)
            + aws_ant.get("Lambda-Captura", 0.0)
            + aws_ant.get("Lambda-BronzeToSilver", 0.0)
            + aws_ant.get("Lambda-SilverToGold", 0.0)
        )
        gasto_diario_ant.append(aws_ant_total)

    primeiro_mes_fluxo = (ano, mes) == primeiro_mes
    if primeiro_mes_fluxo:
        gasto_mes_anterior = None
        variacao_vs_mes_anterior_usd = None
        variacao_vs_mes_anterior_pct = None
        variacao_media_diaria_pct = None
        valor_media_dia_mes_anterior = None
        mes_anterior_acumulado = None
    else:
        gasto_mes_anterior = round(sum(gasto_diario_ant), 2)
        variacao_vs_mes_anterior_usd = round(projecao_fechamento - gasto_mes_anterior, 2)
        variacao_vs_mes_anterior_pct = (
            round((variacao_vs_mes_anterior_usd / gasto_mes_anterior) * 100.0, 1)
            if gasto_mes_anterior > 0
            else 0.0
        )

        media_diaria_ant = (sum(gasto_diario_ant) / len(gasto_diario_ant)) if gasto_diario_ant else 0.0
        valor_media_dia_mes_anterior = round(media_diaria_ant, 2)
        variacao_media_diaria_pct = (
            round(((gasto_medio_diario - media_diaria_ant) / media_diaria_ant) * 100.0, 1)
            if media_diaria_ant > 0
            else 0.0
        )

        acumulado_ant = acumulado([round(v, 2) for v in gasto_diario_ant])
        mes_anterior_acumulado = alinhar_mes_anterior(acumulado_ant, dias_no_mes)

    composicao = [
        {"categoria": "Processamento", "valor_usd": round(comp_lambda, 2)},
        {"categoria": "Servidor", "valor_usd": round(comp_ec2, 2)},
        {"categoria": "Armazenamento", "valor_usd": round(comp_s3, 2)},
    ]
    for item in composicao:
        item["pct"] = round((item["valor_usd"] / gasto_mes) * 100.0, 1) if gasto_mes > 0 else 0.0

    if mes_fechado or dias_decorridos == 0:
        projecao_serie = []
    else:
        projecao_serie = []
        for dia in range(dias_decorridos, dias_no_mes + 1):
            valor = round(gasto_mes + (gasto_medio_diario * (dia - dias_decorridos)), 2)
            projecao_serie.append({"dia": dia, "acumulado_usd": valor})

    metadata = metadados_aeroporto.get((id_empresa, id_aeroporto), {"codigoAeroporto": ""})
    data_referencia = f"{ano:04d}-{mes:02d}-{max(dias_decorridos, 1):02d}"
    pct_mes_decorrido = round((dias_decorridos / dias_no_mes) * 100.0, 1) if dias_no_mes > 0 else 0.0

    composicao_brl = [
        {
            "categoria": item["categoria"],
            "valor_brl": em_brl(float(item["valor_usd"]), usd_brl),
            "pct": item["pct"],
        }
        for item in composicao
    ]

    serie_diaria_brl = [
        {
            "dia": item["dia"],
            "gasto_brl": em_brl(float(item["gasto_usd"]), usd_brl),
            "acumulado_brl": em_brl(float(item["acumulado_usd"]), usd_brl),
        }
        for item in serie_diaria
    ]

    projecao_serie_brl = [
        {
            "dia": item["dia"],
            "acumulado_brl": em_brl(float(item["acumulado_usd"]), usd_brl),
        }
        for item in projecao_serie
    ]

    mes_anterior_acumulado_brl = (
        [em_brl(float(valor), usd_brl) for valor in mes_anterior_acumulado]
        if mes_anterior_acumulado is not None
        else None
    )

    return {
        "idEmpresa": id_empresa,
        "idAeroporto": id_aeroporto,
        "codigoAeroporto": metadata["codigoAeroporto"],
        "client_id": metadata["codigoAeroporto"],
        "cotacao_usd_brl": round(usd_brl, 4),
        "periodo": f"{ano:04d}-{mes:02d}",
        "mes_fechado": mes_fechado,
        "data_referencia": data_referencia,
        "dias_no_mes": dias_no_mes,
        "dias_decorridos": dias_decorridos,
        "dias_restantes": dias_restantes,
        "pct_mes_decorrido": pct_mes_decorrido,
        "gasto_mes_brl": em_brl(gasto_mes, usd_brl),
        "projecao_fechamento_brl": em_brl(projecao_fechamento, usd_brl),
        "gasto_mes_anterior_brl": em_brl(gasto_mes_anterior, usd_brl),
        "variacao_vs_mes_anterior_brl": em_brl(variacao_vs_mes_anterior_usd, usd_brl),
        "variacao_vs_mes_anterior_pct": variacao_vs_mes_anterior_pct,
        "gasto_medio_diario_brl": em_brl(gasto_medio_diario, usd_brl),
        "valor_media_dia_mes_anterior_brl": em_brl(valor_media_dia_mes_anterior, usd_brl),
        "variacao_media_diaria_pct": variacao_media_diaria_pct,
        "dia_mais_caro": {"dia": dia_mais_caro["dia"], "valor_brl": em_brl(dia_mais_caro["valor_usd"], usd_brl)},
        "dia_mais_barato": {"dia": dia_mais_barato["dia"], "valor_brl": em_brl(dia_mais_barato["valor_usd"], usd_brl)},
        "composicao": composicao_brl,
        "serie_diaria": serie_diaria_brl,
        "mes_anterior_acumulado": mes_anterior_acumulado_brl,
        "projecao_serie": projecao_serie_brl,
    }


def _normalizar_prefixo(prefixo: str) -> str:
    return "/".join([p for p in prefixo.split("/") if p])


def _parse_silver_key(key: str, prefixo_silver: str) -> tuple[int, int, int, int] | None:
    partes = [p for p in key.split("/") if p]
    prefixo_partes = [p for p in _normalizar_prefixo(prefixo_silver).split("/") if p]

    if len(partes) < len(prefixo_partes) + 4:
        return None

    if partes[: len(prefixo_partes)] != prefixo_partes:
        return None

    idx = len(prefixo_partes)
    if partes[idx + 2] != "financeiro":
        return None

    nome_arquivo = partes[-1]
    match = PADRAO_ARQUIVO_SILVER.match(nome_arquivo)
    if match is None:
        return None

    try:
        id_empresa = int(partes[idx])
        id_aeroporto = int(partes[idx + 1])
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
    base = _normalizar_prefixo(prefixo_silver)
    return f"{base}/{id_empresa}/{id_aeroporto}/financeiro/awsCustoDiario_{ano:04d}-{mes:02d}-financeiro.csv"


def _gold_key(prefixo_gold: str, id_empresa: int, id_aeroporto: int, ano: int, mes: int) -> str:
    base = _normalizar_prefixo(prefixo_gold)
    return f"{base}/financeiro/{id_empresa}/{id_aeroporto}/{ano:04d}-{mes:02d}.json"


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
        ano_ant, mes_ant = mes_anterior(ano, mes)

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
            primeiro_mes=primeiro_mes,
        )

        gold_key = _gold_key(prefixo_gold, id_empresa, id_aeroporto, ano, mes)
        s3.put_object(
            Bucket=bucket,
            Key=gold_key,
            Body=json.dumps(json_gold, ensure_ascii=False, indent=2).encode("utf-8"),
            ContentType="application/json; charset=utf-8",
        )

        results.append({"silver": key, "gold": gold_key})

    return {"processed": len(results), "details": results}
