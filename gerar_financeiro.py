import calendar
import csv
import os
import random
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import mysql.connector
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"

INTERVALO_GERACAO_SEGUNDOS = 10
# Versao para rodar de 6 em 6 horas (descomente para usar no lugar de 10s):
# INTERVALO_GERACAO_SEGUNDOS = int(timedelta(hours=6).total_seconds())

INTERVALO_RECARREGAR_BANCO = timedelta(hours=6)

TZ_BRASILIA = ZoneInfo("America/Sao_Paulo")
TZ_UTC = ZoneInfo("UTC")

INICIO_PERIODO = datetime(2026, 8, 1, 0, 0, 0, tzinfo=TZ_BRASILIA)
PASSO_REGISTRO = timedelta(hours=6)

REGISTROS_DIA = 4
REGIAO_AWS_SAOPAULO = "sa-east-1"
MINUTOS_MES_AWS = 43_800

DISTRIBUICAO_HORA = {0: 0.10, 6: 0.35, 12: 0.35, 18: 0.20}

load_dotenv()
URL_LAMBDA = os.getenv("URL_LAMBDA", "").strip()

SQL_AEROPORTOS_ATIVOS = """
    SELECT
        a.fkEmpresa AS idEmpresa,
        a.idAeroporto,
        a.codigoAeroporto,
        COALESCE(SUM(CASE WHEN s.statusAtividade = 1 THEN 1 ELSE 0 END), 0) AS servidoresAtivos
    FROM aeroporto a
    LEFT JOIN servidor s ON s.fkAeroporto = a.idAeroporto
    WHERE a.statusAtividade = 1
    GROUP BY a.fkEmpresa, a.idAeroporto, a.codigoAeroporto
"""

FALLBACK_AEROPORTOS = [
    {"idEmpresa": 1, "idAeroporto": 1, "codigoAeroporto": "GRU", "servidoresAtivos": 3},
    {"idEmpresa": 1, "idAeroporto": 2, "codigoAeroporto": "CGH", "servidoresAtivos": 3},
    {"idEmpresa": 2, "idAeroporto": 3, "codigoAeroporto": "VCP", "servidoresAtivos": 3},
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
        "custo_mensal_usd": 77.44,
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


def conectar_banco():
    try:
        return mysql.connector.connect(
            host=os.getenv("DB_HOST"),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            database=os.getenv("DB_NAME"),
            port=os.getenv("DB_PORT"),
        )
    except mysql.connector.Error as erro:
        print(f"Aviso: nao foi possivel conectar ao MySQL ({erro}). Usando fallback de aeroportos.")
        return None


def carregar_aeroportos_do_banco() -> list[dict[str, int | str]]:
    conexao = conectar_banco()
    if conexao is None:
        return FALLBACK_AEROPORTOS

    cursor = None
    try:
        cursor = conexao.cursor()
        cursor.execute(SQL_AEROPORTOS_ATIVOS)
        linhas = cursor.fetchall()

        aeroportos: list[dict[str, int | str]] = []
        for id_empresa, id_aeroporto, codigo_aeroporto, servidores_ativos in linhas:
            if id_empresa is None or id_aeroporto is None:
                continue
            aeroportos.append(
                {
                    "idEmpresa": int(id_empresa),
                    "idAeroporto": int(id_aeroporto),
                    "codigoAeroporto": str(codigo_aeroporto or "SEM_CODIGO").strip() or "SEM_CODIGO",
                    "servidoresAtivos": max(int(servidores_ativos or 0), 0),
                }
            )

        if aeroportos:
            print(f"Aeroportos carregados do banco: {len(aeroportos)}")
            return aeroportos

        print("Aviso: consulta ao banco nao retornou aeroportos ativos. Usando fallback.")
        return FALLBACK_AEROPORTOS
    except mysql.connector.Error as erro:
        print(f"Aviso: erro ao buscar aeroportos no MySQL ({erro}). Usando fallback.")
        return FALLBACK_AEROPORTOS
    finally:
        if cursor is not None:
            cursor.close()
        conexao.close()


def hora_bucket_6h(timestamp: datetime) -> int:
    return (timestamp.hour // 6) * 6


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
    fator_hora = DISTRIBUICAO_HORA[hora_bucket_6h(timestamp)]
    fator_tendencia = fator_mes(timestamp)
    ruido = random.uniform(0.85, 1.15)
    return max(fim_de_semana * fator_hora * fator_tendencia * ruido, 0.1)


def timestamp_utc_iso(ts_brasilia: datetime) -> str:
    return ts_brasilia.astimezone(TZ_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def usage_value(service: str, timestamp: datetime) -> float:
    if service == "EC2":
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


def gerar_base_plataforma(timestamp: datetime) -> list[dict[str, str]]:
    dias_no_mes = calendar.monthrange(timestamp.year, timestamp.month)[1]
    fator_variavel = fator_carga_operacional(timestamp)
    linhas: list[dict[str, str]] = []

    for service, config in SERVICOS_AWS.items():
        if service == "S3":
            custo = custo_s3_rateado_com_carryover(timestamp)
        else:
            base = config["custo_mensal_usd"] / (dias_no_mes * REGISTROS_DIA)
            custo = base * (0.7 + 0.3 * fator_variavel) if config["fator_variavel"] else base
            custo *= random.uniform(1.0 - config["ruido"], 1.0 + config["ruido"])

        linhas.append(
            {
                "timestamp_utc": timestamp_utc_iso(timestamp),
                "_mes_ref": timestamp.strftime("%Y-%m"),
                "service": service,
                "region": config["region"],
                "aws_cost_usd": f"{max(custo, 0.0):.4f}",
                "usage_value": f"{usage_value(service, timestamp):.4f}",
                "usage_unit": config["usage_unit"],
            }
        )

    return linhas


def escrever_linhas_csv(caminho: Path, colunas: list[str], linhas: list[dict[str, str]]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    escrever_cabecalho = not caminho.exists()
    with caminho.open("a", newline="", encoding="utf-8") as arquivo:
        writer = csv.DictWriter(arquivo, fieldnames=colunas, delimiter=";")
        if escrever_cabecalho:
            writer.writeheader()
        for linha in linhas:
            writer.writerow(linha)


def montar_chave_s3_financeiro(id_empresa: int, id_aeroporto: int, nome_arquivo: str) -> str:
    return f"01-bronze/{id_empresa}/{id_aeroporto}/financeiro/{nome_arquivo}"


def enviar_csv_para_lambda(caminho_csv: Path, chave_s3: str) -> bool:
    if not URL_LAMBDA:
        print(f"Aviso: URL_LAMBDA nao configurada. Upload nao enviado para {chave_s3}.")
        return False

    try:
        with caminho_csv.open("rb") as arquivo:
            conteudo = arquivo.read()

        requisicao = urllib.request.Request(
            f"{URL_LAMBDA}?filename={quote(chave_s3, safe='/')}",
            data=conteudo,
            method="POST",
            headers={"Content-Type": "text/csv"},
        )

        with urllib.request.urlopen(requisicao) as resposta:
            if resposta.status != 200:
                raise RuntimeError(f"resposta HTTP {resposta.status}")
    except Exception as erro:
        print(f"Falha no envio para Lambda ({chave_s3}): {erro}")
        return False

    print(f"CSV enviado para Lambda: {chave_s3}")
    return True


def gerar_lote_por_aeroporto(
    timestamp: datetime,
    aeroportos: list[dict[str, int | str]],
) -> dict[tuple[int, int, str], list[dict[str, str]]]:
    linhas_plataforma = gerar_base_plataforma(timestamp)
    saida: dict[tuple[int, int, str], list[dict[str, str]]] = {}

    for linha in linhas_plataforma:
        mes_txt = linha["_mes_ref"]
        custo_total = float(linha["aws_cost_usd"])
        usage_total = float(linha["usage_value"])

        for aeroporto in aeroportos:
            id_empresa = int(aeroporto["idEmpresa"])
            id_aeroporto = int(aeroporto["idAeroporto"])
            servidores_ativos = max(int(aeroporto.get("servidoresAtivos", 0)), 0)
            fator_servidores = servidores_ativos / 3.0

            chave = (id_empresa, id_aeroporto, mes_txt)
            saida.setdefault(chave, []).append(
                {
                    "timestamp_utc": linha["timestamp_utc"],
                    "idEmpresa": str(id_empresa),
                    "idAeroporto": str(id_aeroporto),
                    "codigoAeroporto": str(aeroporto["codigoAeroporto"]),
                    "service": linha["service"],
                    "region": linha["region"],
                    "aws_cost_usd": f"{(custo_total * fator_servidores):.4f}",
                    "usage_value": f"{usage_total:.4f}",
                    "usage_unit": linha["usage_unit"],
                }
            )

    return saida


def main() -> None:
    aeroportos = carregar_aeroportos_do_banco()
    proxima_recarga_banco = datetime.now(TZ_BRASILIA) + INTERVALO_RECARREGAR_BANCO

    print("Iniciando geracao financeira em loop.")
    print(f"Intervalo do loop: {INTERVALO_GERACAO_SEGUNDOS}s")
    print(f"Aeroportos em uso: {len(aeroportos)}")
    print("Para encerrar, pressione Ctrl+C.")

    try:
        while True:
            timestamp_atual = datetime.now(TZ_BRASILIA)

            if timestamp_atual >= proxima_recarga_banco:
                aeroportos = carregar_aeroportos_do_banco()
                proxima_recarga_banco = timestamp_atual + INTERVALO_RECARREGAR_BANCO
                print(
                    f"[{timestamp_atual.strftime('%Y-%m-%d %H:%M:%S')}] "
                    f"aeroportos recarregados do banco: {len(aeroportos)}"
                )

            lotes = gerar_lote_por_aeroporto(timestamp_atual, aeroportos)
            total_linhas = 0

            for (id_empresa, id_aeroporto, mes_txt), linhas in sorted(lotes.items()):
                pasta = PASTA_BRONZE / str(id_empresa) / str(id_aeroporto)
                arquivo = pasta / f"awsCusto_{mes_txt}-financeiro.csv"
                escrever_linhas_csv(arquivo, COLUNAS_AWS, linhas)
                chave_s3 = montar_chave_s3_financeiro(id_empresa, id_aeroporto, arquivo.name)
                enviar_csv_para_lambda(arquivo, chave_s3)
                total_linhas += len(linhas)

            print(
                f"[{datetime.now(TZ_BRASILIA).strftime('%Y-%m-%d %H:%M:%S')}] "
                f"gerado_ts={timestamp_atual.strftime('%Y-%m-%d %H:%M:%S')} "
                f"linhas={total_linhas}"
            )

            time.sleep(INTERVALO_GERACAO_SEGUNDOS)
    except KeyboardInterrupt:
        print("\nGeracao encerrada pelo usuario.")


if __name__ == "__main__":
    main()
