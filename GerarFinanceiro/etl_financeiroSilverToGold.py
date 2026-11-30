import argparse
import calendar
import csv
import json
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

ORCAMENTO_PADRAO = {
    "alpha": 1300.0,
    "beta": 700.0,
    "gamma": 460.0,
    "delta": 230.0,
}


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
    dict[tuple[int, int, int], dict[str, float]],
    dict[tuple[int, int, int], dict[str, int]],
    list[tuple[int, int]],
    dict[tuple[int, int], set[str]],
]:
    arquivos = sorted(PASTA_SILVER.glob("*/awsCustoDiario_*.csv"))
    if not arquivos:
        return {}, {}, [], {}

    dados_aws: dict[tuple[int, int, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    dados_voos: dict[tuple[int, int, int], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    meses: set[tuple[int, int]] = set()
    clientes_por_mes: dict[tuple[int, int], set[str]] = defaultdict(set)

    for arquivo in arquivos:
        client_id = arquivo.parent.name.lower()
        with arquivo.open("r", newline="", encoding="utf-8") as fp:
            leitor = csv.DictReader(fp, delimiter=";")
            voos_dia_cliente: dict[tuple[int, int, int], int] = {}

            for linha in leitor:
                try:
                    dt = datetime.strptime((linha.get("date") or "").strip(), "%Y-%m-%d")
                except ValueError:
                    continue

                service = (linha.get("service") or "").strip()
                if service not in SERVICOS:
                    continue

                chave_dia = (dt.year, dt.month, dt.day)
                meses.add((dt.year, dt.month))
                clientes_por_mes[(dt.year, dt.month)].add(client_id)

                dados_aws[chave_dia][service] += para_float(linha.get("aws_cost_usd"))

                flights = para_int(linha.get("flights"))
                if chave_dia not in voos_dia_cliente:
                    voos_dia_cliente[chave_dia] = flights
                else:
                    voos_dia_cliente[chave_dia] = max(voos_dia_cliente[chave_dia], flights)

            for chave_dia, flights in voos_dia_cliente.items():
                dados_voos[chave_dia][client_id] = flights

    return dados_aws, dados_voos, sorted(meses), clientes_por_mes


def construir_json_cliente_mes(
    client_id: str,
    ano: int,
    mes: int,
    dados_aws: dict[tuple[int, int, int], dict[str, float]],
    dados_voos: dict[tuple[int, int, int], dict[str, int]],
    usd_brl: float,
    equipe_brl_mensal: float,
    margem: float,
    orcamento_mensal: float,
    primeiro_mes: tuple[int, int],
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
        chave = (ano, mes, dia)
        voos_clientes = dados_voos.get(chave, {})
        voos_total_dia = sum(voos_clientes.values())
        voos_cliente = voos_clientes.get(client_id, 0)

        share = (voos_cliente / voos_total_dia) if voos_total_dia > 0 else 0.0
        if voos_total_dia > 0:
            dias_com_dados.append(dia)

        aws_servicos = dados_aws.get(chave, {})
        aws_ec2 = aws_servicos.get("EC2", 0.0) * share
        aws_s3 = aws_servicos.get("S3", 0.0) * share
        aws_lambda = (
            aws_servicos.get("Lambda-Captura", 0.0)
            + aws_servicos.get("Lambda-BronzeToSilver", 0.0)
            + aws_servicos.get("Lambda-SilverToGold", 0.0)
        ) * share
        aws_total_rateado = aws_ec2 + aws_s3 + aws_lambda

        gasto_cliente = (aws_total_rateado + (equipe_dia_usd * share)) * (1.0 + margem)

        comp_ec2 += aws_ec2
        comp_s3 += aws_s3
        comp_lambda += aws_lambda

        gasto_diario.append(gasto_cliente)
        voos_diarios.append(voos_cliente)

    dias_decorridos = max(dias_com_dados) if dias_com_dados else 0
    mes_fechado = dias_decorridos == dias_no_mes
    dias_restantes = max(dias_no_mes - dias_decorridos, 0)

    gasto_mes = round(sum(gasto_diario[:dias_decorridos]), 2) if dias_decorridos > 0 else 0.0
    voos_mes = sum(voos_diarios[:dias_decorridos]) if dias_decorridos > 0 else 0
    gasto_medio_diario = round((gasto_mes / dias_decorridos), 2) if dias_decorridos > 0 else 0.0

    if mes_fechado:
        projecao_fechamento = gasto_mes
    else:
        projecao_fechamento = round(gasto_mes + (gasto_medio_diario * dias_restantes), 2)

    orcamento_consumido_pct = round((gasto_mes / orcamento_mensal) * 100.0, 1) if orcamento_mensal > 0 else 0.0
    projecao_consumo_pct = round((projecao_fechamento / orcamento_mensal) * 100.0, 1) if orcamento_mensal > 0 else 0.0
    folga_projetada = round(orcamento_mensal - projecao_fechamento, 2)

    serie_diaria = []
    acumulado_usd = 0.0
    for dia in range(1, dias_decorridos + 1):
        valor = round(gasto_diario[dia - 1], 2)
        acumulado_usd = round(acumulado_usd + valor, 2)
        serie_diaria.append(
            {
                "dia": dia,
                "gasto_usd": valor,
                "acumulado_usd": acumulado_usd,
                "voos": voos_diarios[dia - 1],
            }
        )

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
    voos_diarios_ant = []
    equipe_dia_ant_usd = (equipe_brl_mensal / usd_brl) / dias_no_mes_anterior if usd_brl > 0 else 0.0
    for dia in range(1, dias_no_mes_anterior + 1):
        chave_ant = (ano_ant, mes_ant, dia)
        voos_clientes_ant = dados_voos.get(chave_ant, {})
        voos_total_ant = sum(voos_clientes_ant.values())
        voos_cliente_ant = voos_clientes_ant.get(client_id, 0)
        share_ant = (voos_cliente_ant / voos_total_ant) if voos_total_ant > 0 else 0.0

        aws_ant = dados_aws.get(chave_ant, {})
        aws_ant_rateado = (
            aws_ant.get("EC2", 0.0)
            + aws_ant.get("S3", 0.0)
            + aws_ant.get("Lambda-Captura", 0.0)
            + aws_ant.get("Lambda-BronzeToSilver", 0.0)
            + aws_ant.get("Lambda-SilverToGold", 0.0)
        ) * share_ant
        gasto_ant = (aws_ant_rateado + (equipe_dia_ant_usd * share_ant)) * (1.0 + margem)

        gasto_diario_ant.append(gasto_ant)
        voos_diarios_ant.append(voos_cliente_ant)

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
        {
            "categoria": "Tratamento e processamento dos dados",
            "valor_usd": round(comp_lambda, 2),
        },
        {
            "categoria": "Armazenamento dos dados coletados",
            "valor_usd": round(comp_s3, 2),
        },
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

    data_referencia = f"{ano:04d}-{mes:02d}-{max(dias_decorridos, 1):02d}"
    pct_mes_decorrido = round((dias_decorridos / dias_no_mes) * 100.0, 1) if dias_no_mes > 0 else 0.0

    return {
        "client_id": client_id,
        "periodo": f"{ano:04d}-{mes:02d}",
        "mes_fechado": mes_fechado,
        "data_referencia": data_referencia,
        "dias_no_mes": dias_no_mes,
        "dias_decorridos": dias_decorridos,
        "dias_restantes": dias_restantes,
        "pct_mes_decorrido": pct_mes_decorrido,
        "orcamento_mensal_usd": round(orcamento_mensal, 2),
        "gasto_mes_usd": gasto_mes,
        "orcamento_consumido_pct": orcamento_consumido_pct,
        "projecao_fechamento_usd": projecao_fechamento,
        "projecao_consumo_pct": projecao_consumo_pct,
        "folga_projetada_usd": folga_projetada,
        "gasto_mes_anterior_usd": gasto_mes_anterior,
        "variacao_vs_mes_anterior_usd": variacao_vs_mes_anterior_usd,
        "variacao_vs_mes_anterior_pct": variacao_vs_mes_anterior_pct,
        "gasto_medio_diario_usd": gasto_medio_diario,
        "variacao_media_diaria_pct": variacao_media_diaria_pct,
        "voos_mes": voos_mes,
        "voos_mes_anterior_mesmo_periodo": voos_mes_anterior_mesmo_periodo,
        "variacao_voos_pct": variacao_voos_pct,
        "custo_por_voo_usd": custo_por_voo,
        "dia_mais_caro": dia_mais_caro,
        "dia_mais_barato": dia_mais_barato,
        "composicao": composicao,
        "serie_diaria": serie_diaria,
        "mes_anterior_acumulado": mes_anterior_acumulado,
        "projecao_serie": projecao_serie,
    }


def processar_todos(
    usd_brl: float,
    equipe_brl_mensal: float,
    margem: float,
    orcamentos: dict[str, float],
) -> None:
    dados_aws, dados_voos, meses, clientes_por_mes = carregar_silver()
    if not meses:
        print(f"Nenhum arquivo encontrado em: {PASTA_SILVER}/*/awsCustoDiario_YYYY-MM.csv")
        return

    primeiro_mes = meses[0]
    total_arquivos = 0

    for ano, mes in meses:
        clientes_mes = sorted(clientes_por_mes.get((ano, mes), set()))
        for client_id in clientes_mes:
            json_gold = construir_json_cliente_mes(
                client_id=client_id,
                ano=ano,
                mes=mes,
                dados_aws=dados_aws,
                dados_voos=dados_voos,
                usd_brl=usd_brl,
                equipe_brl_mensal=equipe_brl_mensal,
                margem=margem,
                orcamento_mensal=orcamentos.get(client_id, 0.0),
                primeiro_mes=primeiro_mes,
            )

            caminho_saida = PASTA_GOLD / client_id / f"{ano:04d}-{mes:02d}.json"
            caminho_saida.parent.mkdir(parents=True, exist_ok=True)
            with caminho_saida.open("w", encoding="utf-8") as arquivo_json:
                json.dump(json_gold, arquivo_json, ensure_ascii=False, indent=2)

            total_arquivos += 1
            print(f"gold={client_id}/{ano:04d}-{mes:02d}.json")

    print(f"Concluido silver->gold. jsons_gerados={total_arquivos}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "ETL financeiro silver->gold lendo 02-silver/<empresa>/awsCustoDiario_YYYY-MM.csv "
            "e gerando 03-gold/<empresa>/YYYY-MM.json."
        )
    )
    parser.add_argument("--usdBrl", type=float, default=5.40)
    parser.add_argument("--equipeMensalBrl", type=float, default=10000.0)
    parser.add_argument("--margem", type=float, default=0.15)
    parser.add_argument("--orcamentoAlpha", type=float, default=ORCAMENTO_PADRAO["alpha"])
    parser.add_argument("--orcamentoBeta", type=float, default=ORCAMENTO_PADRAO["beta"])
    parser.add_argument("--orcamentoGamma", type=float, default=ORCAMENTO_PADRAO["gamma"])
    parser.add_argument("--orcamentoDelta", type=float, default=ORCAMENTO_PADRAO["delta"])
    args = parser.parse_args()

    processar_todos(
        usd_brl=args.usdBrl,
        equipe_brl_mensal=args.equipeMensalBrl,
        margem=args.margem,
        orcamentos={
            "alpha": args.orcamentoAlpha,
            "beta": args.orcamentoBeta,
            "gamma": args.orcamentoGamma,
            "delta": args.orcamentoDelta,
        },
    )


if __name__ == "__main__":
    main()
