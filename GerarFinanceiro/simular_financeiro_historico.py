import argparse
import calendar
import csv
import random
import re
from datetime import datetime, timedelta
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
ARQUIVO_SQL = BASE_DIR / "montech.sql"
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"

INICIO_PERIODO = datetime(2026, 8, 1, 0, 0, 0)
FIM_PERIODO_INCLUSIVO = datetime(2026, 11, 20, 18, 0, 0)
PASSO_REGISTRO = timedelta(hours=6)

REGISTROS_DIA = 4
SEMENTE_PADRAO = 42
REGIAO_AWS = "us-east-1"

DISTRIBUICAO_HORA = {0: 0.10, 6: 0.35, 12: 0.35, 18: 0.20}
TENDENCIA_MENSAL = {
    (2026, 8): 1.0,
    (2026, 9): 1.015,
    (2026, 10): 1.015 * 1.047,
    (2026, 11): 1.015 * 1.047 * 1.006,
}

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


def remover_comentarios_linha(sql_texto: str) -> str:
    linhas = []
    for linha in sql_texto.splitlines():
        if "--" in linha:
            linha = linha.split("--", 1)[0]
        linhas.append(linha)
    return "\n".join(linhas)


def extrair_blocos_insert(sql_texto: str, tabela: str) -> list[tuple[list[str], str]]:
    padrao = re.compile(
        rf"INSERT\s+INTO\s+{re.escape(tabela)}\s*\((.*?)\)\s*VALUES\s*(.*?);",
        re.IGNORECASE | re.DOTALL,
    )
    blocos = []
    for match in padrao.finditer(sql_texto):
        colunas = [col.strip() for col in match.group(1).split(",")]
        valores = match.group(2).strip()
        blocos.append((colunas, valores))
    return blocos


def quebrar_tuplas(valores_txt: str) -> list[str]:
    tuplas = []
    atual = []
    nivel = 0
    em_aspas_simples = False
    em_aspas_duplas = False

    for ch in valores_txt:
        if ch == "'" and not em_aspas_duplas:
            em_aspas_simples = not em_aspas_simples
        elif ch == '"' and not em_aspas_simples:
            em_aspas_duplas = not em_aspas_duplas

        if ch == "(" and not em_aspas_simples and not em_aspas_duplas:
            if nivel == 0:
                atual = []
            nivel += 1
        if nivel > 0:
            atual.append(ch)
        if ch == ")" and not em_aspas_simples and not em_aspas_duplas:
            nivel -= 1
            if nivel == 0:
                tuplas.append("".join(atual))

    return tuplas


def quebrar_campos_tupla(tupla_txt: str) -> list[str]:
    conteudo = tupla_txt.strip()[1:-1]
    campos = []
    atual = []
    em_aspas_simples = False
    em_aspas_duplas = False

    for ch in conteudo:
        if ch == "'" and not em_aspas_duplas:
            em_aspas_simples = not em_aspas_simples
            atual.append(ch)
            continue
        if ch == '"' and not em_aspas_simples:
            em_aspas_duplas = not em_aspas_duplas
            atual.append(ch)
            continue
        if ch == "," and not em_aspas_simples and not em_aspas_duplas:
            campos.append("".join(atual).strip())
            atual = []
            continue
        atual.append(ch)

    campos.append("".join(atual).strip())
    return campos


def converter_valor_sql(valor: str):
    txt = valor.strip()
    if txt.upper() == "NULL":
        return None
    if len(txt) >= 2 and ((txt[0] == "'" and txt[-1] == "'") or (txt[0] == '"' and txt[-1] == '"')):
        return txt[1:-1]
    if re.fullmatch(r"-?\d+", txt):
        return int(txt)
    if re.fullmatch(r"-?\d+\.\d+", txt):
        return float(txt)
    return txt


def ler_registros_insert(sql_texto: str, tabela: str) -> list[dict]:
    registros = []
    for colunas, valores_txt in extrair_blocos_insert(sql_texto, tabela):
        for tupla_txt in quebrar_tuplas(valores_txt):
            campos = quebrar_campos_tupla(tupla_txt)
            if len(campos) != len(colunas):
                continue
            registro = {}
            for idx, coluna in enumerate(colunas):
                registro[coluna] = converter_valor_sql(campos[idx])
            registros.append(registro)
    return registros


def carregar_aeroportos_do_sql(caminho_sql: Path) -> list[dict]:
    sql_texto = caminho_sql.read_text(encoding="utf-8")
    sql_limpo = remover_comentarios_linha(sql_texto)

    empresas_insert = ler_registros_insert(sql_limpo, "empresa")
    aeroportos_insert = ler_registros_insert(sql_limpo, "aeroporto")

    empresas_ativas: dict[int, dict] = {}
    for idx, registro in enumerate(empresas_insert, start=1):
        id_empresa = int(registro.get("idEmpresa") or idx)
        if int(registro.get("statusAtividade") or 1) != 1:
            continue
        empresas_ativas[id_empresa] = {
            "idEmpresa": id_empresa,
            "razaoSocial": str(registro.get("razaoSocial") or "").strip(),
        }

    aeroportos = []
    for idx, registro in enumerate(aeroportos_insert, start=1):
        id_aeroporto = int(registro.get("idAeroporto") or idx)
        if int(registro.get("statusAtividade") or 1) != 1:
            continue

        id_empresa = int(registro.get("fkEmpresa") or 0)
        if id_empresa not in empresas_ativas:
            continue

        aeroportos.append(
            {
                "idEmpresa": id_empresa,
                "idAeroporto": id_aeroporto,
                "codigoAeroporto": str(registro.get("codigoAeroporto") or "").strip(),
                "nomeAeroporto": str(registro.get("nome") or "").strip(),
                "razaoSocial": empresas_ativas[id_empresa]["razaoSocial"],
            }
        )

    aeroportos.sort(key=lambda a: (a["idEmpresa"], a["idAeroporto"]))
    return aeroportos


def definir_base_voos_por_aeroporto(aeroportos: list[dict]) -> dict[int, int]:
    referencias = [340, 180, 120, 90, 60, 45, 30]
    base_por_aeroporto: dict[int, int] = {}
    for idx, aeroporto in enumerate(aeroportos):
        base_por_aeroporto[aeroporto["idAeroporto"]] = referencias[idx] if idx < len(referencias) else 30
    return base_por_aeroporto


def gerar_timestamps() -> list[datetime]:
    timestamps = []
    atual = INICIO_PERIODO
    while atual <= FIM_PERIODO_INCLUSIVO:
        timestamps.append(atual)
        atual += PASSO_REGISTRO
    return timestamps


def fator_mes(timestamp: datetime) -> float:
    return TENDENCIA_MENSAL[(timestamp.year, timestamp.month)]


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


def timestamp_utc_iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def usage_value(service: str, timestamp: datetime) -> float:
    if service == "EC2":
        return 12.0
    if service.startswith("Lambda"):
        return 1080.0
    semanas_desde_inicio = (timestamp - INICIO_PERIODO).days / 7.0
    return 3.0 * (1.0 + semanas_desde_inicio * 0.01)


def gerar_base_plataforma(
    timestamps: list[datetime],
    voos_total_por_timestamp: dict[datetime, int],
) -> list[dict[str, str]]:
    total_mes: dict[tuple[int, int], list[int]] = {}
    for ts, total in voos_total_por_timestamp.items():
        total_mes.setdefault((ts.year, ts.month), []).append(total)

    media_mes = {
        chave: (sum(valores) / len(valores) if valores else 1.0)
        for chave, valores in total_mes.items()
    }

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
            "Gera dados financeiros bronze por aeroporto com base no montech.sql, "
            "em 01-bronze/<idEmpresa>/<idAeroporto>/awsCusto_YYYY-MM.csv."
        )
    )
    parser.add_argument("--semente", type=int, default=SEMENTE_PADRAO)
    args = parser.parse_args()

    if not ARQUIVO_SQL.exists():
        raise FileNotFoundError(f"Arquivo SQL nao encontrado: {ARQUIVO_SQL}")

    random.seed(args.semente)
    aeroportos = carregar_aeroportos_do_sql(ARQUIVO_SQL)
    if not aeroportos:
        raise ValueError("Nenhum aeroporto ativo encontrado no montech.sql")

    base_voos = definir_base_voos_por_aeroporto(aeroportos)
    aeroporto_por_id = {a["idAeroporto"]: a for a in aeroportos}

    timestamps = gerar_timestamps()
    voos_por_timestamp: dict[datetime, dict[int, int]] = {}
    voos_total_por_timestamp: dict[datetime, int] = {}
    for ts in timestamps:
        voos = gerar_voos_por_aeroporto(ts, base_voos)
        voos_por_timestamp[ts] = voos
        voos_total_por_timestamp[ts] = sum(voos.values())

    linhas_plataforma = gerar_base_plataforma(timestamps, voos_total_por_timestamp)

    saida: dict[tuple[int, int, str], list[dict[str, str]]] = {}
    for linha in linhas_plataforma:
        ts_txt = linha["timestamp_utc"]
        ts = datetime.strptime(ts_txt, "%Y-%m-%dT%H:%M:%SZ")
        mes_txt = ts.strftime("%Y-%m")
        total_voos = voos_total_por_timestamp.get(ts, 0)
        custo_total = float(linha["aws_cost_usd"])
        usage_total = float(linha["usage_value"])

        for aeroporto in aeroportos:
            id_empresa = aeroporto["idEmpresa"]
            id_aeroporto = aeroporto["idAeroporto"]
            voos_aeroporto = voos_por_timestamp[ts][id_aeroporto]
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
        info = aeroporto_por_id[id_aeroporto]
        print(
            f"Gerado: {arquivo} registros={len(linhas)} "
            f"aeroporto={info['codigoAeroporto']}"
        )


if __name__ == "__main__":
    main()
