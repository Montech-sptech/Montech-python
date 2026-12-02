import argparse
import csv
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"
PASTA_SILVER = PASTA_FINANCEIRO_CSVS / "02-silver"

VALORES_NULOS = {"", "null", "none", "nan", "n/a", "na", "nil"}


def valor_invalido(valor: str | None) -> bool:
    if valor is None:
        return True
    return valor.strip().lower() in VALORES_NULOS


def processar_csv_empresa(caminho_bronze: Path) -> tuple[int, int, int]:
    total_lidas = 0
    total_validas = 0
    total_invalidas = 0

    with caminho_bronze.open("r", newline="", encoding="utf-8") as arquivo:
        leitor = csv.DictReader(arquivo, delimiter=";")
        colunas = leitor.fieldnames or []

        if not colunas:
            print(f"Aviso: arquivo sem cabecalho valido ignorado: {caminho_bronze}")
            return 0, 0, 0

        linhas_saida: list[dict[str, str]] = []
        for linha in leitor:
            total_lidas += 1

            if any(valor_invalido(linha.get(coluna)) for coluna in colunas):
                total_invalidas += 1
                continue

            linhas_saida.append({coluna: str(linha.get(coluna, "")) for coluna in colunas})
            total_validas += 1

    id_empresa = caminho_bronze.parent.parent.name
    id_aeroporto = caminho_bronze.parent.name
    pasta_aeroporto_silver = PASTA_SILVER / id_empresa / id_aeroporto
    pasta_aeroporto_silver.mkdir(parents=True, exist_ok=True)

    parte_mes = caminho_bronze.stem.replace("awsCusto_", "")
    caminho_silver = pasta_aeroporto_silver / f"awsCustoDiario_{parte_mes}.csv"
    with caminho_silver.open("w", newline="", encoding="utf-8") as arquivo_saida:
        writer = csv.DictWriter(arquivo_saida, fieldnames=colunas, delimiter=";")
        writer.writeheader()
        for linha in linhas_saida:
            writer.writerow(linha)

    print(
        f"empresa={id_empresa} aeroporto={id_aeroporto} bronze={caminho_bronze.name} silver={caminho_silver.name} "
        f"lidas={total_lidas} validas={total_validas} removidas={total_invalidas}"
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
        lidas, validas, saida = processar_csv_empresa(caminho_bronze)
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
            "Executa ETL financeiro bronze->silver lendo 01-bronze/<idEmpresa>/<idAeroporto>/awsCusto_YYYY-MM.csv "
            "e gerando 02-silver/<idEmpresa>/<idAeroporto>/awsCustoDiario_YYYY-MM.csv "
            "com os mesmos dados do bronze, removendo somente linhas com campos faltando ou nulos."
        )
    )
    parser.parse_args()
    processar_todos()


if __name__ == "__main__":
    main()
