import argparse
import calendar
import csv
import json
from urllib.error import URLError
from urllib.request import urlopen
from collections import defaultdict
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_SILVER = PASTA_FINANCEIRO_CSVS / "02-silver"
PASTA_GOLD = PASTA_FINANCEIRO_CSVS / "03-gold"

SERVICOS = {
    "S3",
    "EC2",
    "Lambda-Captura",
    "Lambda-BronzeToSilver",
    "Lambda-SilverToGold",
}

URL_AWESOMEAPI_USDBRL = "https://economia.awesomeapi.com.br/json/last/USD-BRL"


def para_float(valor: str | None) -> float:
    try:
        return float((valor or "").strip())
    except (TypeError, ValueError):
        return 0.0


def para_int(valor: str | None) -> int:
    try:
        return int((valor or "").strip())
    except (TypeError, ValueError):
        return 0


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


def carregar_silver() -> tuple[
    dict[tuple[int, int, int, int], dict[str, float]],
    dict[tuple[int, int, int, int], int],
    dict[tuple[int, int, int], int],
    dict[tuple[int, int], set[tuple[int, int]]],
    dict[tuple[int, int], dict[str, str]],
]:
    arquivos = sorted(PASTA_SILVER.glob("*/*/awsCustoDiario_*.csv"))
    if not arquivos:
        return {}, {}, {}, {}, {}

    aws_por_dia_aeroporto: dict[tuple[int, int, int, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    voos_por_dia_aeroporto: dict[tuple[int, int, int, int], int] = {}
    voos_totais_dia: dict[tuple[int, int, int], int] = defaultdict(int)
    aeroportos_por_mes: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
    metadados_aeroporto: dict[tuple[int, int], dict[str, str]] = {}

    for arquivo in arquivos:
        with arquivo.open("r", newline="", encoding="utf-8") as fp:
            leitor = csv.DictReader(fp, delimiter=";")
            for linha in leitor:
                try:
                    dt = datetime.strptime((linha.get("date") or "").strip(), "%Y-%m-%d")
                except ValueError:
                    continue

                id_empresa = para_int(linha.get("idEmpresa"))
                id_aeroporto = para_int(linha.get("idAeroporto"))
                if id_empresa <= 0 or id_aeroporto <= 0:
                    continue

                service = (linha.get("service") or "").strip()
                if service not in SERVICOS:
                    continue

                chave_aeroporto = (id_empresa, id_aeroporto)
                chave_dia = (dt.year, dt.month, dt.day)
                chave_dia_aeroporto = (id_empresa, id_aeroporto, dt.year, dt.month, dt.day)
                chave_mes = (dt.year, dt.month)

                metadados_aeroporto[chave_aeroporto] = {
                    "codigoAeroporto": (linha.get("codigoAeroporto") or "").strip(),
                }

                aws_por_dia_aeroporto[chave_dia_aeroporto][service] += para_float(linha.get("aws_cost_usd"))

                flights = para_int(linha.get("flights"))
                if chave_dia_aeroporto not in voos_por_dia_aeroporto:
                    voos_por_dia_aeroporto[chave_dia_aeroporto] = flights
                    voos_totais_dia[chave_dia] += flights

                aeroportos_por_mes[chave_mes].add(chave_aeroporto)

    return aws_por_dia_aeroporto, voos_por_dia_aeroporto, voos_totais_dia, aeroportos_por_mes, metadados_aeroporto


def construir_json_aeroporto_mes(
    id_empresa: int,
    id_aeroporto: int,
    ano: int,
    mes: int,
    aws_por_dia_aeroporto: dict[tuple[int, int, int, int], dict[str, float]],
    voos_por_dia_aeroporto: dict[tuple[int, int, int, int], int],
    voos_totais_dia: dict[tuple[int, int, int], int],
    metadados_aeroporto: dict[tuple[int, int], dict[str, str]],
    usd_brl: float,
    equipe_brl_mensal: float,
    margem: float,
    orcamento_total_mensal_usd: float,
    primeiro_mes: tuple[int, int],
    qtd_aeroportos_ativos: int,
) -> dict:
    dias_no_mes = calendar.monthrange(ano, mes)[1]
    equipe_dia_usd = (equipe_brl_mensal / usd_brl) / dias_no_mes if usd_brl > 0 else 0.0

    gasto_diario: list[float] = []
    voos_diarios: list[int] = []
    comp_ec2 = 0.0
    comp_lambda = 0.0
    comp_s3 = 0.0
    dias_com_dados = []

    for dia in range(1, dias_no_mes + 1):
        chave_dia_aeroporto = (id_empresa, id_aeroporto, ano, mes, dia)
        chave_dia = (ano, mes, dia)

        voos_aeroporto = voos_por_dia_aeroporto.get(chave_dia_aeroporto, 0)
        voos_total_dia = voos_totais_dia.get(chave_dia, 0)
        share_equipe = (voos_aeroporto / voos_total_dia) if voos_total_dia > 0 else (1.0 / max(qtd_aeroportos_ativos, 1))

        aws_servicos = aws_por_dia_aeroporto.get(chave_dia_aeroporto, {})
        aws_ec2 = aws_servicos.get("EC2", 0.0)
        aws_s3 = aws_servicos.get("S3", 0.0)
        aws_lambda = (
            aws_servicos.get("Lambda-Captura", 0.0)
            + aws_servicos.get("Lambda-BronzeToSilver", 0.0)
            + aws_servicos.get("Lambda-SilverToGold", 0.0)
        )
        aws_dia = aws_ec2 + aws_s3 + aws_lambda

        gasto_dia = (aws_dia + (equipe_dia_usd * share_equipe)) * (1.0 + margem)

        if aws_dia > 0 or voos_aeroporto > 0:
            dias_com_dados.append(dia)

        comp_ec2 += aws_ec2
        comp_s3 += aws_s3
        comp_lambda += aws_lambda

        gasto_diario.append(gasto_dia)
        voos_diarios.append(voos_aeroporto)

    dias_decorridos = max(dias_com_dados) if dias_com_dados else 0
    mes_fechado = dias_decorridos == dias_no_mes
    dias_restantes = max(dias_no_mes - dias_decorridos, 0)

    gasto_mes = round(sum(gasto_diario[:dias_decorridos]), 2) if dias_decorridos > 0 else 0.0
    voos_mes = sum(voos_diarios[:dias_decorridos]) if dias_decorridos > 0 else 0
    gasto_medio_diario = round((gasto_mes / dias_decorridos), 2) if dias_decorridos > 0 else 0.0
    projecao_fechamento = gasto_mes if mes_fechado else round(gasto_mes + (gasto_medio_diario * dias_restantes), 2)

    voos_mes_total = 0
    for dia in range(1, dias_decorridos + 1):
        voos_mes_total += voos_totais_dia.get((ano, mes, dia), 0)
    share_orcamento = (voos_mes / voos_mes_total) if voos_mes_total > 0 else (1.0 / max(qtd_aeroportos_ativos, 1))
    orcamento_mensal = round(orcamento_total_mensal_usd * share_orcamento, 2)

    orcamento_consumido_pct = round((gasto_mes / orcamento_mensal) * 100.0, 1) if orcamento_mensal > 0 else 0.0
    projecao_consumo_pct = round((projecao_fechamento / orcamento_mensal) * 100.0, 1) if orcamento_mensal > 0 else 0.0
    folga_projetada = round(orcamento_mensal - projecao_fechamento, 2)

    serie_diaria = []
    acumulado_usd = 0.0
    for dia in range(1, dias_decorridos + 1):
        valor = round(gasto_diario[dia - 1], 2)
        acumulado_usd = round(acumulado_usd + valor, 2)
        serie_diaria.append({"dia": dia, "gasto_usd": valor, "acumulado_usd": acumulado_usd, "voos": voos_diarios[dia - 1]})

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
    equipe_dia_ant_usd = (equipe_brl_mensal / usd_brl) / dias_no_mes_anterior if usd_brl > 0 else 0.0

    gasto_diario_ant = []
    voos_diarios_ant = []
    for dia in range(1, dias_no_mes_anterior + 1):
        chave_ant_aeroporto = (id_empresa, id_aeroporto, ano_ant, mes_ant, dia)
        chave_ant_dia = (ano_ant, mes_ant, dia)

        voos_ant = voos_por_dia_aeroporto.get(chave_ant_aeroporto, 0)
        voos_total_ant = voos_totais_dia.get(chave_ant_dia, 0)
        share_equipe_ant = (voos_ant / voos_total_ant) if voos_total_ant > 0 else (1.0 / max(qtd_aeroportos_ativos, 1))

        aws_ant = aws_por_dia_aeroporto.get(chave_ant_aeroporto, {})
        aws_ant_total = (
            aws_ant.get("EC2", 0.0)
            + aws_ant.get("S3", 0.0)
            + aws_ant.get("Lambda-Captura", 0.0)
            + aws_ant.get("Lambda-BronzeToSilver", 0.0)
            + aws_ant.get("Lambda-SilverToGold", 0.0)
        )
        gasto_ant = (aws_ant_total + (equipe_dia_ant_usd * share_equipe_ant)) * (1.0 + margem)

        gasto_diario_ant.append(gasto_ant)
        voos_diarios_ant.append(voos_ant)

    primeiro_mes_fluxo = (ano, mes) == primeiro_mes
    if primeiro_mes_fluxo:
        gasto_mes_anterior = None
        variacao_vs_mes_anterior_usd = None
        variacao_vs_mes_anterior_pct = None
        variacao_media_diaria_pct = None
        voos_mes_anterior_mesmo_periodo = None
        variacao_voos_pct = None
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
        variacao_media_diaria_pct = (
            round(((gasto_medio_diario - media_diaria_ant) / media_diaria_ant) * 100.0, 1)
            if media_diaria_ant > 0
            else 0.0
        )

        periodo_comparacao = min(dias_decorridos, len(voos_diarios_ant))
        voos_mes_anterior_mesmo_periodo = sum(voos_diarios_ant[:periodo_comparacao])
        variacao_voos_pct = (
            round(((voos_mes - voos_mes_anterior_mesmo_periodo) / voos_mes_anterior_mesmo_periodo) * 100.0, 1)
            if voos_mes_anterior_mesmo_periodo > 0
            else 0.0
        )

        acumulado_ant = acumulado([round(v, 2) for v in gasto_diario_ant])
        mes_anterior_acumulado = alinhar_mes_anterior(acumulado_ant, dias_no_mes)

    custo_por_voo = round((gasto_mes / voos_mes), 2) if voos_mes > 0 else 0.0
    comp_aws_total = comp_ec2 + comp_lambda + comp_s3
    comp_equipe_margem = round(gasto_mes - comp_aws_total, 2)

    composicao = [
        {"categoria": "Servidor da aplicação", "valor_usd": round(comp_ec2, 2)},
        {"categoria": "Tratamento e processamento dos dados", "valor_usd": round(comp_lambda, 2)},
        {"categoria": "Armazenamento dos dados coletados", "valor_usd": round(comp_s3, 2)},
        {"categoria": "Equipe e margem", "valor_usd": comp_equipe_margem},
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
            "voos": item["voos"],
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
        "orcamento_mensal_brl": em_brl(orcamento_mensal, usd_brl),
        "gasto_mes_brl": em_brl(gasto_mes, usd_brl),
        "orcamento_consumido_pct": orcamento_consumido_pct,
        "projecao_fechamento_brl": em_brl(projecao_fechamento, usd_brl),
        "projecao_consumo_pct": projecao_consumo_pct,
        "folga_projetada_brl": em_brl(folga_projetada, usd_brl),
        "gasto_mes_anterior_brl": em_brl(gasto_mes_anterior, usd_brl),
        "variacao_vs_mes_anterior_brl": em_brl(variacao_vs_mes_anterior_usd, usd_brl),
        "variacao_vs_mes_anterior_pct": variacao_vs_mes_anterior_pct,
        "gasto_medio_diario_brl": em_brl(gasto_medio_diario, usd_brl),
        "variacao_media_diaria_pct": variacao_media_diaria_pct,
        "voos_mes": voos_mes,
        "voos_mes_anterior_mesmo_periodo": voos_mes_anterior_mesmo_periodo,
        "variacao_voos_pct": variacao_voos_pct,
        "custo_por_voo_brl": em_brl(custo_por_voo, usd_brl),
        "dia_mais_caro": {"dia": dia_mais_caro["dia"], "valor_brl": em_brl(dia_mais_caro["valor_usd"], usd_brl)},
        "dia_mais_barato": {"dia": dia_mais_barato["dia"], "valor_brl": em_brl(dia_mais_barato["valor_usd"], usd_brl)},
        "composicao": composicao_brl,
        "serie_diaria": serie_diaria_brl,
        "mes_anterior_acumulado": mes_anterior_acumulado_brl,
        "projecao_serie": projecao_serie_brl,
    }


def processar_todos(
    usd_brl: float,
    equipe_brl_mensal: float,
    margem: float,
    orcamento_total_mensal_usd: float,
) -> None:
    (
        aws_por_dia_aeroporto,
        voos_por_dia_aeroporto,
        voos_totais_dia,
        aeroportos_por_mes,
        metadados_aeroporto,
    ) = carregar_silver()

    if not aeroportos_por_mes:
        print(f"Nenhum arquivo encontrado em: {PASTA_SILVER}/<idEmpresa>/<idAeroporto>/awsCustoDiario_YYYY-MM.csv")
        return

    meses = sorted(aeroportos_por_mes.keys())
    primeiro_mes = meses[0]
    qtd_aeroportos_ativos = len(metadados_aeroporto)

    total_arquivos = 0
    for ano, mes in meses:
        for id_empresa, id_aeroporto in sorted(aeroportos_por_mes[(ano, mes)]):
            json_gold = construir_json_aeroporto_mes(
                id_empresa=id_empresa,
                id_aeroporto=id_aeroporto,
                ano=ano,
                mes=mes,
                aws_por_dia_aeroporto=aws_por_dia_aeroporto,
                voos_por_dia_aeroporto=voos_por_dia_aeroporto,
                voos_totais_dia=voos_totais_dia,
                metadados_aeroporto=metadados_aeroporto,
                usd_brl=usd_brl,
                equipe_brl_mensal=equipe_brl_mensal,
                margem=margem,
                orcamento_total_mensal_usd=orcamento_total_mensal_usd,
                primeiro_mes=primeiro_mes,
                qtd_aeroportos_ativos=qtd_aeroportos_ativos,
            )

            caminho_saida = PASTA_GOLD / str(id_empresa) / str(id_aeroporto) / f"{ano:04d}-{mes:02d}.json"
            caminho_saida.parent.mkdir(parents=True, exist_ok=True)
            with caminho_saida.open("w", encoding="utf-8") as arquivo_json:
                json.dump(json_gold, arquivo_json, ensure_ascii=False, indent=2)

            total_arquivos += 1
            print(f"gold={id_empresa}/{id_aeroporto}/{ano:04d}-{mes:02d}.json")

    print(f"Concluido silver->gold. jsons_gerados={total_arquivos}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "ETL financeiro silver->gold lendo 02-silver/<idEmpresa>/<idAeroporto>/awsCustoDiario_YYYY-MM.csv "
            "e gerando 03-gold/<idEmpresa>/<idAeroporto>/YYYY-MM.json."
        )
    )
    parser.add_argument("--usdBrlFallback", type=float, default=5.40)
    parser.add_argument("--equipeMensalBrl", type=float, default=10000.0)
    parser.add_argument("--margem", type=float, default=0.15)
    parser.add_argument("--orcamentoTotalMensalUsd", type=float, default=2690.0)
    args = parser.parse_args()

    cotacao_usd_brl = obter_cotacao_usd_brl_awesomeapi(args.usdBrlFallback)

    processar_todos(
        usd_brl=cotacao_usd_brl,
        equipe_brl_mensal=args.equipeMensalBrl,
        margem=args.margem,
        orcamento_total_mensal_usd=args.orcamentoTotalMensalUsd,
    )


if __name__ == "__main__":
    main()
