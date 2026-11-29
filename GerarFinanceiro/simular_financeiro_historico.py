import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path


CAMPOS_CSV = [
    "timestamp",
    "idAeroporto",
    "custo_ec2",
    "custo_s3",
    "custo_Ingest",
    "custo_BronzeToSilver",
    "custo_SilverToGold",
]


def nome_arquivo(id_aeroporto: int, referencia: datetime) -> str:
    return f"{id_aeroporto}_{referencia.strftime('%Y-%m')}.csv"


def custo_variado(valor_base: float, variacao_percentual: float) -> float:
    fator = random.uniform(1.0 - variacao_percentual, 1.0 + variacao_percentual)
    return max(round(valor_base * fator, 6), 0.0)


def montar_linha(
    id_empresa: int,
    id_aeroporto: int,
    agora: datetime,
    variacao_percentual: float,
) -> dict:
    _ = id_empresa
    custo_ec2 = custo_variado(0.0007030, variacao_percentual)
    custo_s3 = custo_variado(0.0000544, variacao_percentual)
    custo_ingest = custo_variado(0.0003810, variacao_percentual)
    custo_bronze_to_silver = custo_variado(0.0003810, variacao_percentual)
    custo_silver_to_gold = custo_variado(0.0003810, variacao_percentual)

    return {
        "timestamp": agora.strftime("%Y-%m-%d %H:%M:%S"),
        "idAeroporto": id_aeroporto,
        "custo_ec2": f"{custo_ec2:.6f}",
        "custo_s3": f"{custo_s3:.6f}",
        "custo_Ingest": f"{custo_ingest:.6f}",
        "custo_BronzeToSilver": f"{custo_bronze_to_silver:.6f}",
        "custo_SilverToGold": f"{custo_silver_to_gold:.6f}",
    }


def primeiro_dia_mes(ano: int, mes: int) -> datetime:
    return datetime(ano, mes, 1, 0, 0, 0)


def deslocar_mes(data_base: datetime, delta_meses: int) -> datetime:
    indice = (data_base.year * 12 + (data_base.month - 1)) + delta_meses
    ano = indice // 12
    mes = (indice % 12) + 1
    return primeiro_dia_mes(ano, mes)


def escrever_periodo(
    path_csv: Path,
    id_empresa: int,
    id_aeroporto: int,
    inicio_periodo: datetime,
    fim_periodo_exclusivo: datetime,
    variacao_percentual: float,
) -> int:
    total_linhas = 0
    atual = inicio_periodo

    path_csv.parent.mkdir(parents=True, exist_ok=True)
    with path_csv.open("w", newline="", encoding="utf-8") as arquivo:
        writer = csv.DictWriter(arquivo, fieldnames=CAMPOS_CSV, delimiter=";")
        writer.writeheader()

        while atual < fim_periodo_exclusivo:
            linha = montar_linha(
                id_empresa=id_empresa,
                id_aeroporto=id_aeroporto,
                agora=atual,
                variacao_percentual=max(variacao_percentual, 0.0),
            )
            writer.writerow(linha)
            total_linhas += 1
            atual += timedelta(hours=6)

    return total_linhas


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Gera historico em CSVs mensais na pasta financeiroCSVS: "
            "2 meses anteriores completos + mes atual ate o momento atual."
        )
    )
    parser.add_argument("--idEmpresa", type=int, default=1)
    parser.add_argument("--idAeroporto", type=int, default=1)
    parser.add_argument(
        "--variacaoPercentual",
        type=float,
        default=0.05,
        help="Variacao aleatoria por registro (0.05 = +-5%%).",
    )
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    pasta_saida = base_dir / "financeiroCSVS"

    agora = datetime.now()
    mes_atual = primeiro_dia_mes(agora.year, agora.month)
    mes_inicio = deslocar_mes(mes_atual, -2)

    print("Gerando historico: 2 meses anteriores completos + mes atual parcial...")

    for i in range(3):
        inicio_mes = deslocar_mes(mes_inicio, i)
        arquivo_mes = pasta_saida / nome_arquivo(args.idAeroporto, inicio_mes)

        if inicio_mes.year == agora.year and inicio_mes.month == agora.month:
            fim_periodo = agora.replace(second=0, microsecond=0) + timedelta(minutes=1)
        else:
            fim_periodo = deslocar_mes(inicio_mes, 1)

        linhas = escrever_periodo(
            path_csv=arquivo_mes,
            id_empresa=args.idEmpresa,
            id_aeroporto=args.idAeroporto,
            inicio_periodo=inicio_mes,
            fim_periodo_exclusivo=fim_periodo,
            variacao_percentual=args.variacaoPercentual,
        )

        print(
            f"mes={inicio_mes.strftime('%Y-%m')} linhas={linhas} "
            f"arquivo={arquivo_mes.name}"
        )

    print("Historico finalizado.")


if __name__ == "__main__":
    main()
