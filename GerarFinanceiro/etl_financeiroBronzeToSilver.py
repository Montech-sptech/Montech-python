import argparse
import csv
import re
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PASTA_FINANCEIRO_CSVS = BASE_DIR / "financeiroCSVS"
PASTA_BRONZE = PASTA_FINANCEIRO_CSVS / "01-bronze"
PASTA_SILVER = PASTA_FINANCEIRO_CSVS / "02-silver"

VALORES_NULOS = {"", "null", "none", "nan", "n/a", "na", "nil"}
PADRAO_ARQUIVO_BRONZE = re.compile(r"^awsCusto_(\d{4}-\d{2})-financeiro\.csv$", re.IGNORECASE)


def valor_invalido(valor: str | None) -> bool:
    if valor is None:
        return True
    return valor.strip().lower() in VALORES_NULOS


def _ler_csv(caminho: Path) -> tuple[list[str], list[dict[str, str]]]:
    with caminho.open("r", newline="", encoding="utf-8") as arquivo:
        leitor = csv.DictReader(arquivo, delimiter=";")
        colunas = leitor.fieldnames or []
        linhas = [{coluna: str(linha.get(coluna, "")) for coluna in colunas} for linha in leitor] if colunas else []
    return colunas, linhas


def _gravar_csv(caminho: Path, colunas: list[str], linhas: list[dict[str, str]]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", newline="", encoding="utf-8") as arquivo_saida:
        writer = csv.DictWriter(arquivo_saida, fieldnames=colunas, delimiter=";")
        writer.writeheader()
        writer.writerows(linhas)


def _dedupe_key(linha: dict[str, str]) -> tuple[str, str]:
    return (linha.get("timestamp_utc", ""), linha.get("service", ""))


def _caminho_silver(caminho_bronze: Path) -> Path:
    nome = caminho_bronze.name
    match = PADRAO_ARQUIVO_BRONZE.match(nome)
    if match is None:
        raise ValueError(f"Nome de arquivo financeiro invalido: {nome}")

    mes_ref = match.group(1)
    id_empresa = caminho_bronze.parents[2].name
    id_aeroporto = caminho_bronze.parents[1].name
    return PASTA_SILVER / id_empresa / id_aeroporto / "financeiro" / f"awsCustoDiario_{mes_ref}-financeiro.csv"


def processar_csv_empresa(caminho_bronze: Path) -> tuple[int, int, int]:
    total_lidas = 0
    total_validas = 0
    total_invalidas = 0

    colunas, linhas_bronze = _ler_csv(caminho_bronze)
    if not colunas:
        print(f"Aviso: arquivo sem cabecalho valido ignorado: {caminho_bronze}")
        return 0, 0, 0

    linhas_validas: list[dict[str, str]] = []
    for linha in linhas_bronze:
        total_lidas += 1
        if any(valor_invalido(linha.get(coluna)) for coluna in colunas):
            total_invalidas += 1
            continue
        linhas_validas.append(linha)
        total_validas += 1

    caminho_silver = _caminho_silver(caminho_bronze)
    linhas_existentes: list[dict[str, str]] = []
    if caminho_silver.exists():
        colunas_existentes, linhas_existentes = _ler_csv(caminho_silver)
        if colunas_existentes:
            colunas = colunas_existentes

    chaves_existentes = {_dedupe_key(linha) for linha in linhas_existentes}
    novas_linhas = [linha for linha in linhas_validas if _dedupe_key(linha) not in chaves_existentes]
    if not novas_linhas:
        id_empresa = caminho_bronze.parents[2].name
        id_aeroporto = caminho_bronze.parents[1].name
        print(
            f"empresa={id_empresa} aeroporto={id_aeroporto} bronze={caminho_bronze.name} silver={caminho_silver.name} "
            f"lidas={total_lidas} validas={total_validas} removidas={total_invalidas} novas=0"
        )
        return total_lidas, total_validas, len(linhas_existentes)

    linhas_saida = linhas_existentes + novas_linhas
    _gravar_csv(caminho_silver, colunas, linhas_saida)

    print(
        f"empresa={caminho_bronze.parents[2].name} aeroporto={caminho_bronze.parents[1].name} "
        f"bronze={caminho_bronze.name} silver={caminho_silver.name} lidas={total_lidas} validas={total_validas} "
        f"removidas={total_invalidas} novas={len(novas_linhas)} total_silver={len(linhas_saida)}"
    )
    return total_lidas, total_validas, len(linhas_saida)


def processar_todos() -> None:
    arquivos_bronze = sorted(PASTA_BRONZE.glob("*/*/financeiro/awsCusto_*-financeiro.csv"))
    if not arquivos_bronze:
        print(
            "Nenhum arquivo awsCusto_YYYY-MM-financeiro.csv encontrado em: "
            f"{PASTA_BRONZE}/<idEmpresa>/<idAeroporto>/financeiro"
        )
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
            "Executa ETL financeiro bronze->silver lendo "
            "01-bronze/<idEmpresa>/<idAeroporto>/financeiro/awsCusto_YYYY-MM-financeiro.csv "
            "e gerando 02-silver/<idEmpresa>/<idAeroporto>/financeiro/awsCustoDiario_YYYY-MM-financeiro.csv."
        )
    )
    parser.parse_args()
    processar_todos()


if __name__ == "__main__":
    main()
