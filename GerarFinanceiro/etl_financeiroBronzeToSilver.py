import argparse
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"
PASTA_SILVER = PASTA_FINANCEIRO_CSVS / "02-silver"

VALORES_NULOS = {"", "null", "none", "nan", "n/a", "na", "nil"}
REGISTROS_DIA = 4

SERVICOS_PERMITIDOS = {
    "S3",
    "EC2",
    "Lambda-Captura",
    "Lambda-BronzeToSilver",
    "Lambda-SilverToGold",
}


def valor_invalido(valor: str | None) -> bool:
    if valor is None:
        return True
    return valor.strip().lower() in VALORES_NULOS


def parse_timestamp_utc(valor: str | None) -> datetime | None:
    if valor_invalido(valor):
        return None
    try:
        return datetime.strptime(str(valor).strip(), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def parse_float_positivo(valor: str | None) -> float | None:
    if valor_invalido(valor):
        return None
    try:
        numero = float(str(valor).strip())
    except (TypeError, ValueError):
        return None
    return numero if numero >= 0 else None


def parse_int_positivo(valor: str | None) -> int | None:
    if valor_invalido(valor):
        return None
    try:
        numero = int(str(valor).strip())
    except (TypeError, ValueError):
        return None
    return numero if numero >= 0 else None


def processar_csv_empresa(caminho_bronze: Path, empresa: str) -> tuple[int, int, int]:
    total_lidas = 0
    total_validas = 0
    total_duplicadas = 0

    custos_por_dia_servico: dict[tuple[str, str], dict[str, float | int | str]] = defaultdict(
        lambda: {
            "soma": 0.0,
            "n_registros": 0,
            "idEmpresa": "",
            "idAeroporto": "",
            "codigoAeroporto": "",
        }
    )
    voos_por_timestamp: dict[str, int] = {}
    chaves_vistas: set[tuple[str, str]] = set()

    with caminho_bronze.open("r", newline="", encoding="utf-8") as arquivo:
        leitor = csv.DictReader(arquivo, delimiter=";")
        for linha in leitor:
            total_lidas += 1

            ts = parse_timestamp_utc(linha.get("timestamp_utc"))
            service = (linha.get("service") or "").strip()
            custo = parse_float_positivo(linha.get("aws_cost_usd"))
            flights = parse_int_positivo(linha.get("flights"))
            id_empresa = (linha.get("idEmpresa") or "").strip()
            id_aeroporto = (linha.get("idAeroporto") or "").strip()
            codigo_aeroporto = (linha.get("codigoAeroporto") or "").strip()

            if (
                not ts
                or service not in SERVICOS_PERMITIDOS
                or custo is None
                or flights is None
                or not id_empresa
                or not id_aeroporto
            ):
                continue

            ts_txt = ts.strftime("%Y-%m-%dT%H:%M:%SZ")
            chave_dedup = (ts_txt, service)
            if chave_dedup in chaves_vistas:
                total_duplicadas += 1
                continue
            chaves_vistas.add(chave_dedup)

            if ts_txt not in voos_por_timestamp:
                voos_por_timestamp[ts_txt] = flights

            chave_agregacao = (ts.strftime("%Y-%m-%d"), service)
            custos_por_dia_servico[chave_agregacao]["soma"] += custo
            custos_por_dia_servico[chave_agregacao]["n_registros"] += 1
            custos_por_dia_servico[chave_agregacao]["idEmpresa"] = id_empresa
            custos_por_dia_servico[chave_agregacao]["idAeroporto"] = id_aeroporto
            custos_por_dia_servico[chave_agregacao]["codigoAeroporto"] = codigo_aeroporto
            total_validas += 1

    voos_por_dia: dict[str, int] = defaultdict(int)
    registros_voos_por_dia: dict[str, int] = defaultdict(int)
    for ts_txt, flights in voos_por_timestamp.items():
        dt = datetime.strptime(ts_txt, "%Y-%m-%dT%H:%M:%SZ")
        data_txt = dt.strftime("%Y-%m-%d")
        voos_por_dia[data_txt] += flights
        registros_voos_por_dia[data_txt] += 1

    linhas_saida = []
    for (data_txt, service), valores in sorted(custos_por_dia_servico.items()):
        n_registros = int(valores["n_registros"])
        soma = float(valores["soma"])
        custo_ajustado = soma * (REGISTROS_DIA / n_registros) if 0 < n_registros < REGISTROS_DIA else soma
        voos_dia = voos_por_dia.get(data_txt, 0)
        n_registros_voos = registros_voos_por_dia.get(data_txt, 0)

        linhas_saida.append(
            {
                "date": data_txt,
                "idEmpresa": str(valores["idEmpresa"]),
                "idAeroporto": str(valores["idAeroporto"]),
                "codigoAeroporto": str(valores["codigoAeroporto"]),
                "service": service,
                "aws_cost_usd": f"{custo_ajustado:.4f}",
                "flights": str(voos_dia),
                "n_registros": str(min(n_registros, n_registros_voos) if n_registros_voos else n_registros),
            }
        )

    id_empresa = caminho_bronze.parent.parent.name
    id_aeroporto = caminho_bronze.parent.name
    pasta_aeroporto_silver = PASTA_SILVER / id_empresa / id_aeroporto
    pasta_aeroporto_silver.mkdir(parents=True, exist_ok=True)

    parte_mes = caminho_bronze.stem.replace("awsCusto_", "")
    caminho_silver = pasta_aeroporto_silver / f"awsCustoDiario_{parte_mes}.csv"
    with caminho_silver.open("w", newline="", encoding="utf-8") as arquivo_saida:
        writer = csv.DictWriter(
            arquivo_saida,
            fieldnames=[
                "date",
                "idEmpresa",
                "idAeroporto",
                "codigoAeroporto",
                "service",
                "aws_cost_usd",
                "flights",
                "n_registros",
            ],
            delimiter=";",
        )
        writer.writeheader()
        for linha in linhas_saida:
            writer.writerow(linha)

    print(
        f"empresa={id_empresa} aeroporto={id_aeroporto} bronze={caminho_bronze.name} silver={caminho_silver.name} "
        f"lidas={total_lidas} validas={total_validas} duplicadas={total_duplicadas} saida={len(linhas_saida)}"
    )
    return total_lidas, total_validas, len(linhas_saida)


def processar_todos() -> None:
    arquivos_bronze = sorted(PASTA_BRONZE.glob("*/*/awsCusto_*.csv"))
    if not arquivos_bronze:
        print(f"Nenhum arquivo awsCusto_YYYY-MM.csv encontrado em: {PASTA_BRONZE}/<idEmpresa>/<idAeroporto>")
        return

    total_lidas = 0
    total_validas = 0
    total_saida = 0

    for caminho_bronze in arquivos_bronze:
        empresa = caminho_bronze.parent.parent.name
        lidas, validas, saida = processar_csv_empresa(caminho_bronze, empresa)
        total_lidas += lidas
        total_validas += validas
        total_saida += saida

    print(
        f"Concluido bronze->silver: arquivos={len(arquivos_bronze)} "
        f"lidas={total_lidas} validas={total_validas} saida={total_saida}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Executa ETL financeiro bronze->silver lendo 01-bronze/<empresa>/awsCusto_YYYY-MM.csv "
            "e gerando 02-silver/<idEmpresa>/<idAeroporto>/awsCustoDiario_YYYY-MM.csv."
        )
    )
    parser.parse_args()
    processar_todos()


if __name__ == "__main__":
    main()
