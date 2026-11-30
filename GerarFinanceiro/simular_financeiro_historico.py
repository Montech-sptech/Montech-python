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
REGIAO_AWS = "us-east-1"

DISTRIBUICAO_HORA = {0: 0.10, 6: 0.35, 12: 0.35, 18: 0.20}

AEROPORTOS = [
    {"idEmpresa": 1, "idAeroporto": 1, "codigoAeroporto": "GRU"},
    {"idEmpresa": 1, "idAeroporto": 2, "codigoAeroporto": "CGH"},
    {"idEmpresa": 2, "idAeroporto": 3, "codigoAeroporto": "VCP"},
]

SERVICOS_AWS = {
    "S3": {"custo_mensal_usd": 2.35, "fator_variavel": True, "ruido": 0.02, "usage_unit": "GB-month"},
    "EC2": {"custo_mensal_usd": 30.37, "fator_variavel": False, "ruido": 0.01, "usage_unit": "instance-hours"},
    "Lambda-Captura": {"custo_mensal_usd": 16.46, "fator_variavel": True, "ruido": 0.02, "usage_unit": "invocations"},
    "Lambda-BronzeToSilver": {"custo_mensal_usd": 16.46, "fator_variavel": True, "ruido": 0.02, "usage_unit": "invocations"},
    "Lambda-SilverToGold": {"custo_mensal_usd": 16.46, "fator_variavel": True, "ruido": 0.02, "usage_unit": "invocations"},
}

COLUNAS_AWS = [
    "timestamp_utc",
    "idEmpresa",
    "idAeroporto",
    "codigoAeroporto",
    "service",
    "region",
    "aws_cost_usd",
    "flights",
    "usage_value",
    "usage_unit",
]


def definir_base_voos_por_aeroporto() -> dict[int, int]:
    referencias = [340, 180, 120, 90, 60, 45, 30]
    base_por_aeroporto = {}
    for idx, aeroporto in enumerate(AEROPORTOS):
        base_por_aeroporto[aeroporto["idAeroporto"]] = referencias[idx] if idx < len(referencias) else 30
    return base_por_aeroporto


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


def gerar_voos_por_aeroporto(timestamp: datetime, base_voos: dict[int, int]) -> dict[int, int]:
    fim_de_semana = 0.88 if timestamp.weekday() >= 5 else 1.0
    fator_hora = DISTRIBUICAO_HORA[timestamp.hour]
    fator_tendencia = fator_mes(timestamp)

    voos = {}
    for id_aeroporto, media_dia in base_voos.items():
        base_registro = media_dia * fim_de_semana * fator_hora * fator_tendencia
        ruido = random.uniform(0.95, 1.05)
        voos[id_aeroporto] = max(int(round(base_registro * ruido)), 0)
    return voos


def timestamp_utc_iso(ts_brasilia: datetime) -> str:
    return ts_brasilia.astimezone(TZ_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def usage_value(service: str, timestamp: datetime) -> float:
    if service == "EC2":
        return 12.0
    if service.startswith("Lambda"):
        return 1080.0
    semanas_desde_inicio = (timestamp - INICIO_PERIODO).days / 7.0
    return 3.0 * (1.0 + semanas_desde_inicio * 0.01)


def gerar_base_plataforma(timestamps: list[datetime], voos_total_por_timestamp: dict[datetime, int]) -> list[dict]:
    total_mes: dict[tuple[int, int], list[int]] = {}
    for ts, total in voos_total_por_timestamp.items():
        total_mes.setdefault((ts.year, ts.month), []).append(total)

    media_mes = {chave: (sum(valores) / len(valores) if valores else 1.0) for chave, valores in total_mes.items()}

    linhas = []
    for ts in timestamps:
        chave_mes = (ts.year, ts.month)
        dias_no_mes = calendar.monthrange(ts.year, ts.month)[1]
        fator_variavel = voos_total_por_timestamp[ts] / (media_mes.get(chave_mes, 1.0) or 1.0)

        for service, config in SERVICOS_AWS.items():
            base = config["custo_mensal_usd"] / (dias_no_mes * REGISTROS_DIA)
            custo = base * (0.7 + 0.3 * fator_variavel) if config["fator_variavel"] else base
            custo *= random.uniform(1.0 - config["ruido"], 1.0 + config["ruido"])
            linhas.append(
                {
                    "_ts_local": ts,
                    "_mes_ref": ts.strftime("%Y-%m"),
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Gera dados financeiros bronze por aeroporto em "
            "01-bronze/<idEmpresa>/<idAeroporto>/awsCusto_YYYY-MM.csv "
            "de 2026-08-01 ate a ultima janela de 6h no horario de Brasilia."
        )
    )
    parser.add_argument("--semente", type=int, default=SEMENTE_PADRAO)
    args = parser.parse_args()

    random.seed(args.semente)
    base_voos = definir_base_voos_por_aeroporto()

    fim_periodo = fim_periodo_inclusivo_atual()
    timestamps = gerar_timestamps(fim_periodo)
    voos_por_timestamp: dict[datetime, dict[int, int]] = {}
    voos_total_por_timestamp: dict[datetime, int] = {}
    for ts in timestamps:
        voos = gerar_voos_por_aeroporto(ts, base_voos)
        voos_por_timestamp[ts] = voos
        voos_total_por_timestamp[ts] = sum(voos.values())

    linhas_plataforma = gerar_base_plataforma(timestamps, voos_total_por_timestamp)

    saida: dict[tuple[int, int, str], list[dict[str, str]]] = {}
    for linha in linhas_plataforma:
        ts_local = linha["_ts_local"]
        mes_txt = linha["_mes_ref"]
        ts_txt = linha["timestamp_utc"]
        total_voos = voos_total_por_timestamp.get(ts_local, 0)
        custo_total = float(linha["aws_cost_usd"])
        usage_total = float(linha["usage_value"])

        for aeroporto in AEROPORTOS:
            id_empresa = aeroporto["idEmpresa"]
            id_aeroporto = aeroporto["idAeroporto"]
            voos_aeroporto = voos_por_timestamp[ts_local][id_aeroporto]
            share = (voos_aeroporto / total_voos) if total_voos > 0 else 0.0

            chave = (id_empresa, id_aeroporto, mes_txt)
            saida.setdefault(chave, []).append(
                {
                    "timestamp_utc": ts_txt,
                    "idEmpresa": str(id_empresa),
                    "idAeroporto": str(id_aeroporto),
                    "codigoAeroporto": aeroporto["codigoAeroporto"],
                    "service": linha["service"],
                    "region": linha["region"],
                    "aws_cost_usd": f"{(custo_total * share):.4f}",
                    "flights": str(voos_aeroporto),
                    "usage_value": f"{(usage_total * share):.4f}",
                    "usage_unit": linha["usage_unit"],
                }
            )

    for (id_empresa, id_aeroporto, mes_txt), linhas in sorted(saida.items()):
        pasta = PASTA_BRONZE / str(id_empresa) / str(id_aeroporto)
        pasta.mkdir(parents=True, exist_ok=True)
        arquivo = pasta / f"awsCusto_{mes_txt}.csv"
        escrever_csv(arquivo, COLUNAS_AWS, linhas)
        print(f"Gerado: {arquivo} registros={len(linhas)}")

    print(
        "Periodo gerado (Brasilia): "
        f"{INICIO_PERIODO.strftime('%Y-%m-%d %H:%M:%S')} ate {fim_periodo.strftime('%Y-%m-%d %H:%M:%S')}"
    )


if __name__ == "__main__":
    main()
