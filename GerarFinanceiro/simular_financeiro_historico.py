import argparse
import calendar
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"

INICIO_PERIODO = datetime(2026, 8, 1, 0, 0, 0)
FIM_PERIODO_INCLUSIVO = datetime(2026, 11, 20, 18, 0, 0)
PASSO_REGISTRO = timedelta(hours=6)

REGISTROS_DIA = 4
SEMENTE_PADRAO = 42
REGIAO_AWS = "us-east-1"

CLIENTES = {
    "alpha": 340,
    "beta": 180,
    "gamma": 120,
    "delta": 60,
}

DISTRIBUICAO_HORA = {
    0: 0.10,
    6: 0.35,
    12: 0.35,
    18: 0.20,
}

TENDENCIA_MENSAL = {
    (2026, 8): 1.0,
    (2026, 9): 1.015,
    (2026, 10): 1.015 * 1.047,
    (2026, 11): 1.015 * 1.047 * 1.006,
}

SERVICOS_AWS = {
    "S3": {
        "custo_mensal_usd": 2.35,
        "fator_variavel": True,
        "ruido": 0.02,
        "usage_unit": "GB-month",
    },
    "EC2": {
        "custo_mensal_usd": 30.37,
        "fator_variavel": False,
        "ruido": 0.01,
        "usage_unit": "instance-hours",
    },
    "Lambda-Captura": {
        "custo_mensal_usd": 16.46,
        "fator_variavel": True,
        "ruido": 0.02,
        "usage_unit": "invocations",
    },
    "Lambda-BronzeToSilver": {
        "custo_mensal_usd": 16.46,
        "fator_variavel": True,
        "ruido": 0.02,
        "usage_unit": "invocations",
    },
    "Lambda-SilverToGold": {
        "custo_mensal_usd": 16.46,
        "fator_variavel": True,
        "ruido": 0.02,
        "usage_unit": "invocations",
    },
}

COLUNAS_AWS = [
    "timestamp_utc",
    "service",
    "region",
    "aws_cost_usd",
    "flights",
    "usage_value",
    "usage_unit",
]


def gerar_timestamps() -> list[datetime]:
    timestamps = []
    atual = INICIO_PERIODO
    while atual <= FIM_PERIODO_INCLUSIVO:
        timestamps.append(atual)
        atual += PASSO_REGISTRO
    return timestamps


def fator_mes(timestamp: datetime) -> float:
    return TENDENCIA_MENSAL[(timestamp.year, timestamp.month)]


def gerar_voos_por_cliente(timestamp: datetime) -> dict[str, int]:
    fim_de_semana = 0.88 if timestamp.weekday() >= 5 else 1.0
    fator_hora = DISTRIBUICAO_HORA[timestamp.hour]
    fator_tendencia = fator_mes(timestamp)

    voos: dict[str, int] = {}
    for cliente, media_dia in CLIENTES.items():
        base_registro = media_dia * fim_de_semana * fator_hora * fator_tendencia
        ruido = random.uniform(0.95, 1.05)
        valor = int(round(base_registro * ruido))
        voos[cliente] = max(valor, 0)

    return voos


def timestamp_utc_iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def usage_value(service: str, timestamp: datetime) -> float:
    if service == "EC2":
        return 12.0
    if service.startswith("Lambda"):
        return 1080.0

    semanas_desde_inicio = (timestamp - INICIO_PERIODO).days / 7.0
    return 3.0 * (1.0 + semanas_desde_inicio * 0.01)


def gerar_linhas_voos(
    timestamps: list[datetime],
) -> tuple[list[dict[str, str]], dict[tuple[int, int], float], dict[datetime, int]]:
    linhas: list[dict[str, str]] = []
    totais_por_mes: dict[tuple[int, int], list[int]] = {}
    total_por_timestamp: dict[datetime, int] = {}

    for ts in timestamps:
        voos_clientes = gerar_voos_por_cliente(ts)
        total_registro = sum(voos_clientes.values())
        total_por_timestamp[ts] = total_registro
        chave_mes = (ts.year, ts.month)
        totais_por_mes.setdefault(chave_mes, []).append(total_registro)

        for client_id, flights in voos_clientes.items():
            linhas.append(
                {
                    "timestamp_utc": timestamp_utc_iso(ts),
                    "client_id": client_id,
                    "flights": str(flights),
                }
            )

    media_por_mes: dict[tuple[int, int], float] = {}
    for chave_mes, totais in totais_por_mes.items():
        media_por_mes[chave_mes] = sum(totais) / len(totais) if totais else 1.0

    return linhas, media_por_mes, total_por_timestamp


def gerar_linhas_aws(
    timestamps: list[datetime],
    media_voos_por_mes: dict[tuple[int, int], float],
    voos_por_timestamp: dict[datetime, int],
) -> list[dict[str, str]]:
    linhas: list[dict[str, str]] = []

    for ts in timestamps:
        chave_mes = (ts.year, ts.month)
        dias_no_mes = calendar.monthrange(ts.year, ts.month)[1]
        media_mes = media_voos_por_mes.get(chave_mes, 1.0) or 1.0
        fator_variavel = voos_por_timestamp[ts] / media_mes

        for service, config in SERVICOS_AWS.items():
            base = config["custo_mensal_usd"] / (dias_no_mes * REGISTROS_DIA)

            if config["fator_variavel"]:
                custo = base * (0.7 + 0.3 * fator_variavel)
            else:
                custo = base

            amplitude = config["ruido"]
            custo *= random.uniform(1.0 - amplitude, 1.0 + amplitude)

            linhas.append(
                {
                    "timestamp_utc": timestamp_utc_iso(ts),
                    "service": service,
                    "region": REGIAO_AWS,
                    "aws_cost_usd": f"{max(custo, 0.0):.4f}",
                    "usage_value": f"{usage_value(service, ts):.4f}",
                    "usage_unit": config["usage_unit"],
                }
            )

    return linhas


def escrever_csv(caminho: Path, colunas: list[str], linhas: list[dict[str, str]]) -> None:
    with caminho.open("w", newline="", encoding="utf-8") as arquivo:
        writer = csv.DictWriter(arquivo, fieldnames=colunas, delimiter=";")
        writer.writeheader()
        for linha in linhas:
            writer.writerow(linha)


def separar_por_empresa(
    linhas_voos: list[dict[str, str]],
    linhas_aws: list[dict[str, str]],
) -> dict[str, dict[str, list[dict[str, str]]]]:
    voos_por_timestamp: dict[str, dict[str, int]] = {}
    total_por_timestamp: dict[str, int] = {}

    for linha in linhas_voos:
        empresa = linha["client_id"]
        ts = linha["timestamp_utc"]
        voos = int(linha["flights"])

        voos_por_timestamp.setdefault(ts, {})[empresa] = voos
        total_por_timestamp[ts] = total_por_timestamp.get(ts, 0) + voos

    aws_por_empresa_mes: dict[str, dict[str, list[dict[str, str]]]] = {empresa: {} for empresa in CLIENTES}
    for linha in linhas_aws:
        ts = linha["timestamp_utc"]
        mes = ts[:7]
        total_voos = total_por_timestamp.get(ts, 0)
        custo_total = float(linha["aws_cost_usd"])
        usage_total = float(linha["usage_value"])

        for empresa in CLIENTES:
            voos_empresa = voos_por_timestamp.get(ts, {}).get(empresa, 0)
            share = (voos_empresa / total_voos) if total_voos > 0 else 0.0

            aws_por_empresa_mes[empresa].setdefault(mes, []).append(
                {
                    "timestamp_utc": ts,
                    "service": linha["service"],
                    "region": linha["region"],
                    "aws_cost_usd": f"{(custo_total * share):.4f}",
                    "flights": str(voos_empresa),
                    "usage_value": f"{(usage_total * share):.4f}",
                    "usage_unit": linha["usage_unit"],
                }
            )

    return aws_por_empresa_mes


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Gera dados brutos financeiros (Bronze) por empresa e por mes, "
            "com custos AWS e coluna flights em um unico CSV."
        )
    )
    parser.add_argument("--semente", type=int, default=SEMENTE_PADRAO)
    args = parser.parse_args()

    random.seed(args.semente)
    timestamps = gerar_timestamps()

    linhas_voos, media_voos_por_mes, voos_por_timestamp = gerar_linhas_voos(timestamps)
    linhas_aws = gerar_linhas_aws(timestamps, media_voos_por_mes, voos_por_timestamp)

    aws_por_empresa_mes = separar_por_empresa(linhas_voos, linhas_aws)

    for empresa in CLIENTES:
        pasta_empresa = PASTA_BRONZE / empresa
        pasta_empresa.mkdir(parents=True, exist_ok=True)

        for mes, linhas_mes in sorted(aws_por_empresa_mes[empresa].items()):
            arquivo_aws = pasta_empresa / f"awsCusto_{mes}.csv"
            escrever_csv(arquivo_aws, COLUNAS_AWS, linhas_mes)
            print(f"Gerado: {arquivo_aws} ({len(linhas_mes)} registros)")


if __name__ == "__main__":
    main()
