import argparse
import calendar
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"

TZ_BRASILIA = ZoneInfo("America/Sao_Paulo")
TZ_UTC = ZoneInfo("UTC")

INICIO_PERIODO = datetime(2026, 8, 1, 0, 0, 0, tzinfo=TZ_BRASILIA)
PASSO_REGISTRO = timedelta(hours=6)

REGISTROS_DIA = 4
SEMENTE_PADRAO = 42
REGIAO_AWS_SAOPAULO = "sa-east-1"
REGIAO_AWS_N_VIRGINIA = "us-east-1"
MINUTOS_MES_AWS = 43_800

DISTRIBUICAO_HORA = {0: 0.10, 6: 0.35, 12: 0.35, 18: 0.20}

AEROPORTOS = [
    {"idEmpresa": 1, "idAeroporto": 1, "codigoAeroporto": "GRU"},
    {"idEmpresa": 1, "idAeroporto": 2, "codigoAeroporto": "CGH"},
    {"idEmpresa": 2, "idAeroporto": 3, "codigoAeroporto": "VCP"},
]

SERVICOS_AWS = {
    "S3": {
        "custo_mensal_usd": 0.23,
        "fator_variavel": True,
        "ruido": 0.10,
        "usage_unit": "GB-month",
        "region": REGIAO_AWS_SAOPAULO,
    },
    "EC2": {
        "custo_mensal_usd": 70.14,
        "fator_variavel": False,
        "ruido": 0.07,
        "usage_unit": "instance-hours",
        "region": REGIAO_AWS_SAOPAULO,
    },
    "Lambda-Captura": {
        "custo_mensal_usd": 1.67,
        "fator_variavel": True,
        "ruido": 0.10,
        "usage_unit": "invocations",
        "region": REGIAO_AWS_SAOPAULO,
    },
    "Lambda-BronzeToSilver": {
        "custo_mensal_usd": 16.58,
        "fator_variavel": True,
        "ruido": 0.10,
        "usage_unit": "invocations",
        "region": REGIAO_AWS_SAOPAULO,
    },
    "Lambda-SilverToGold": {
        "custo_mensal_usd": 16.58,
        "fator_variavel": True,
        "ruido": 0.10,
        "usage_unit": "invocations",
        "region": REGIAO_AWS_SAOPAULO,
    },
    "VPC-IPv4Publico": {
        "custo_mensal_usd": 7.30,
        "fator_variavel": False,
        "ruido": 0.07,
        "usage_unit": "public-ipv4-hours",
        "region": REGIAO_AWS_N_VIRGINIA,
    },
}

COLUNAS_AWS = [
    "timestamp_utc",
    "idEmpresa",
    "idAeroporto",
    "codigoAeroporto",
    "service",
    "region",
    "aws_cost_usd",
    "usage_value",
    "usage_unit",
]


def definir_participacao_por_aeroporto() -> dict[int, float]:
    referencias = [0.48, 0.32, 0.20, 0.10, 0.07, 0.05, 0.03]
    participacao_por_aeroporto = {}
    total = 0.0
    for idx, aeroporto in enumerate(AEROPORTOS):
        valor = referencias[idx] if idx < len(referencias) else 0.03
        participacao_por_aeroporto[aeroporto["idAeroporto"]] = valor
        total += valor

    if total <= 0:
        return {aeroporto["idAeroporto"]: 1.0 / len(AEROPORTOS) for aeroporto in AEROPORTOS}

    return {id_aeroporto: (valor / total) for id_aeroporto, valor in participacao_por_aeroporto.items()}


def fim_periodo_inclusivo_atual() -> datetime:
    agora = datetime.now(TZ_BRASILIA)
    hora_bucket = (agora.hour // 6) * 6
    fim = agora.replace(hour=hora_bucket, minute=0, second=0, microsecond=0)
    if fim < INICIO_PERIODO:
        return INICIO_PERIODO
    return fim


def gerar_timestamps(fim_periodo_inclusivo: datetime) -> list[datetime]:
    timestamps = []
    atual = INICIO_PERIODO
    while atual <= fim_periodo_inclusivo:
        timestamps.append(atual)
        atual += PASSO_REGISTRO
    return timestamps


def fator_mes(timestamp: datetime) -> float:
    indice_mes = (timestamp.year - 2026) * 12 + (timestamp.month - 8)
    if indice_mes <= 0:
        return 1.0

    fator = 1.0
    if indice_mes >= 1:
        fator *= 1.015
    if indice_mes >= 2:
        fator *= 1.047
    if indice_mes >= 3:
        fator *= 1.006 ** (indice_mes - 2)
    return fator


def fator_carga_operacional(timestamp: datetime) -> float:
    fim_de_semana = 0.88 if timestamp.weekday() >= 5 else 1.0
    fator_hora = DISTRIBUICAO_HORA[timestamp.hour]
    fator_tendencia = fator_mes(timestamp)
    ruido = random.uniform(0.85, 1.15)
    return max(fim_de_semana * fator_hora * fator_tendencia * ruido, 0.1)


def timestamp_utc_iso(ts_brasilia: datetime) -> str:
    return ts_brasilia.astimezone(TZ_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def usage_value(service: str, timestamp: datetime) -> float:
    if service in {"EC2", "VPC-IPv4Publico"}:
        return 12.0
    if service.startswith("Lambda"):
        return 1080.0
    if service == "S3":
        minutos_desde_inicio = max((timestamp - INICIO_PERIODO).total_seconds() / 60.0, 0.0)
        return 10.0 + (minutos_desde_inicio / MINUTOS_MES_AWS)
    return 10.0


def custo_s3_acumulado_por_minuto(timestamp: datetime) -> float:
    minutos_desde_inicio = max((timestamp - INICIO_PERIODO).total_seconds() / 60.0, 0.0)
    custo_por_minuto_s3 = SERVICOS_AWS["S3"]["custo_mensal_usd"] / MINUTOS_MES_AWS
    return custo_por_minuto_s3 * minutos_desde_inicio


def custo_s3_rateado_com_carryover(timestamp: datetime) -> float:
    custo_por_minuto_s3 = SERVICOS_AWS["S3"]["custo_mensal_usd"] / MINUTOS_MES_AWS
    custo_janela = custo_por_minuto_s3 * (PASSO_REGISTRO.total_seconds() / 60.0)
    inicio_mes = timestamp.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    carryover = custo_s3_acumulado_por_minuto(inicio_mes)
    dias_no_mes = calendar.monthrange(timestamp.year, timestamp.month)[1]
    registros_no_mes = max(dias_no_mes * REGISTROS_DIA, 1)
    carryover_rateado = carryover / registros_no_mes

    return custo_janela + carryover_rateado


def gerar_base_plataforma(timestamps: list[datetime]) -> list[dict]:
    carga_por_timestamp: dict[datetime, float] = {ts: fator_carga_operacional(ts) for ts in timestamps}
    carga_mes: dict[tuple[int, int], list[float]] = {}
    for ts, carga in carga_por_timestamp.items():
        carga_mes.setdefault((ts.year, ts.month), []).append(carga)

    media_mes = {chave: (sum(valores) / len(valores) if valores else 1.0) for chave, valores in carga_mes.items()}

    linhas = []
    for ts in timestamps:
        chave_mes = (ts.year, ts.month)
        dias_no_mes = calendar.monthrange(ts.year, ts.month)[1]
        fator_variavel = carga_por_timestamp[ts] / (media_mes.get(chave_mes, 1.0) or 1.0)

        for service, config in SERVICOS_AWS.items():
            if service == "S3":
                custo = custo_s3_rateado_com_carryover(ts)
            else:
                base = config["custo_mensal_usd"] / (dias_no_mes * REGISTROS_DIA)
                custo = base * (0.7 + 0.3 * fator_variavel) if config["fator_variavel"] else base
                custo *= random.uniform(1.0 - config["ruido"], 1.0 + config["ruido"])

            linhas.append(
                {
                    "_ts_local": ts,
                    "_mes_ref": ts.strftime("%Y-%m"),
                    "timestamp_utc": timestamp_utc_iso(ts),
                    "service": service,
                    "region": config["region"],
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Gera dados financeiros bronze por aeroporto em "
            "01-bronze/<idEmpresa>/<idAeroporto>/awsCusto_YYYY-MM-financeiro.csv "
            "de 2026-08-01 ate a ultima janela de 6h no horario de Brasilia."
        )
    )
    parser.add_argument("--semente", type=int, default=SEMENTE_PADRAO)
    args = parser.parse_args()

    random.seed(args.semente)
    fim_periodo = fim_periodo_inclusivo_atual()
    timestamps = gerar_timestamps(fim_periodo)
    linhas_plataforma = gerar_base_plataforma(timestamps)

    saida: dict[tuple[int, int, str], list[dict[str, str]]] = {}
    for linha in linhas_plataforma:
        mes_txt = linha["_mes_ref"]
        ts_txt = linha["timestamp_utc"]
        custo_total = float(linha["aws_cost_usd"])
        usage_total = float(linha["usage_value"])

        for aeroporto in AEROPORTOS:
            id_empresa = aeroporto["idEmpresa"]
            id_aeroporto = aeroporto["idAeroporto"]

            chave = (id_empresa, id_aeroporto, mes_txt)
            saida.setdefault(chave, []).append(
                {
                    "timestamp_utc": ts_txt,
                    "idEmpresa": str(id_empresa),
                    "idAeroporto": str(id_aeroporto),
                    "codigoAeroporto": aeroporto["codigoAeroporto"],
                    "service": linha["service"],
                    "region": linha["region"],
                    "aws_cost_usd": f"{custo_total:.4f}",
                    "usage_value": f"{usage_total:.4f}",
                    "usage_unit": linha["usage_unit"],
                }
            )

    for (id_empresa, id_aeroporto, mes_txt), linhas in sorted(saida.items()):
        pasta = PASTA_BRONZE / str(id_empresa) / str(id_aeroporto)
        pasta.mkdir(parents=True, exist_ok=True)
        arquivo = pasta / f"awsCusto_{mes_txt}-financeiro.csv"
        escrever_csv(arquivo, COLUNAS_AWS, linhas)
        print(f"Gerado: {arquivo} registros={len(linhas)}")

    print(
        "Periodo gerado (Brasilia): "
        f"{INICIO_PERIODO.strftime('%Y-%m-%d %H:%M:%S')} ate {fim_periodo.strftime('%Y-%m-%d %H:%M:%S')}"
    )


if __name__ == "__main__":
    main()
