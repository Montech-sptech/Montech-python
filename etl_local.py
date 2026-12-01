"""
Execução local da ETL Montech.

Reutiliza as mesmas transformações usadas pelas Lambdas, mas lê e grava
diretamente nas pastas bronze/, silver/ e gold/, sem AWS ou MySQL.
"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import pandas as pd

from etl_bronze2silver import bronze_to_silver
from etl_silver2gold import (
    atual_from_df,
    diagnostico_from_series,
    java_alertas_from_df,
    parse_silver_csv,
    processos_from_list,
    series_for_day,
)


PASTA_PROJETO = Path(__file__).resolve().parent


def salvar_json(caminho: Path, conteudo: dict) -> None:
    """Salva JSON válido, convertendo NaN/inf e tipos do Pandas para JSON nativo."""
    def normalizar(valor):
        if isinstance(valor, dict):
            return {str(chave): normalizar(item) for chave, item in valor.items()}
        if isinstance(valor, (list, tuple)):
            return [normalizar(item) for item in valor]
        if isinstance(valor, (pd.Timestamp,)):
            return valor.isoformat()
        if hasattr(valor, "item"):
            valor = valor.item()
        if isinstance(valor, float) and not math.isfinite(valor):
            return None
        if pd.isna(valor) if not isinstance(valor, (str, bytes)) else False:
            return None
        return valor

    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8") as arquivo:
        json.dump(
            normalizar(conteudo),
            arquivo,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )


def executar_bronze_para_silver(bronze_root: Path, silver_root: Path) -> int:
    """Processa todos os CSVs de componentes encontrados recursivamente na Bronze."""
    arquivos = sorted(bronze_root.rglob("*-components.csv"))
    if not arquivos:
        print(f"Nenhum arquivo '*-components.csv' encontrado em: {bronze_root}")
        return 0

    processados = 0
    for arquivo in arquivos:
        try:
            relativo = arquivo.relative_to(bronze_root)
            if len(relativo.parts) < 6:
                print(f"[IGNORADO] Estrutura de pastas inesperada: {relativo}")
                continue

            resultado = bronze_to_silver(
                str(arquivo),
                str(silver_root),
                bronze_root=str(bronze_root),
            )
            processados += 1
            print(f"[BRONZE -> SILVER] {relativo}")
            print(f"  Componentes: {resultado.get('components')}")
            if resultado.get("processes"):
                print(f"  Processos: {resultado['processes']}")
        except Exception as erro:
            print(f"[ERRO BRONZE -> SILVER] {arquivo}: {erro}")

    print(f"Arquivos Bronze processados: {processados}/{len(arquivos)}")
    return processados


def _agrupar_arquivos_silver(silver_root: Path):
    """Agrupa arquivos Silver por empresa/aeroporto/token."""
    grupos = defaultdict(list)
    for arquivo in sorted(silver_root.rglob("*-components.csv")):
        try:
            relativo = arquivo.relative_to(silver_root)
        except ValueError:
            continue
        if len(relativo.parts) < 6:
            print(f"[IGNORADO] Caminho Silver fora do padrão: {relativo}")
            continue
        empresa, aeroporto_pasta, token = relativo.parts[:3]
        grupos[(empresa, aeroporto_pasta, token)].append(arquivo)
    return grupos


def _carregar_processos(silver_root: Path, empresa: str, aeroporto_pasta: str, token: str):
    pasta_token = silver_root / empresa / aeroporto_pasta / token
    arquivos = sorted(pasta_token.rglob("*-processos.json"))
    if not arquivos:
        return None

    # A captura gera um JSON por janela; o mais recente representa o estado atual.
    arquivo_recente = arquivos[-1]
    try:
        with arquivo_recente.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
        if isinstance(dados, list):
            return dados
        print(f"[AVISO] Formato inesperado no arquivo de processos: {arquivo_recente}")
    except (OSError, json.JSONDecodeError) as erro:
        print(f"[AVISO] Não foi possível ler {arquivo_recente}: {erro}")
    return None


def executar_silver_para_gold(silver_root: Path, gold_root: Path) -> int:
    """Gera os artefatos Gold no mesmo formato lógico produzido pela Lambda."""
    grupos = _agrupar_arquivos_silver(silver_root)
    if not grupos:
        print(f"Nenhum CSV de componentes encontrado em: {silver_root}")
        return 0

    processados = 0
    for (empresa, aeroporto_pasta, token), arquivos in grupos.items():
        partes = []
        for arquivo in arquivos:
            try:
                partes.append(parse_silver_csv(str(arquivo)))
            except Exception as erro:
                print(f"[AVISO] Silver ignorado ({arquivo}): {erro}")

        if not partes:
            continue

        df = pd.concat(partes, ignore_index=True)
        if "TimeStamp" not in df.columns:
            print(f"[IGNORADO] Coluna TimeStamp ausente para o token {token}")
            continue

        df = df.dropna(subset=["TimeStamp"]).sort_values("TimeStamp").reset_index(drop=True)
        if df.empty:
            print(f"[IGNORADO] Nenhum timestamp válido para o token {token}")
            continue

        if "IdAeroporto" in df.columns:
            ids_aeroporto = pd.to_numeric(df["IdAeroporto"], errors="coerce").dropna()
        else:
            ids_aeroporto = pd.Series(dtype="float64")

        if ids_aeroporto.empty:
            try:
                aeroporto_id = int(aeroporto_pasta)
            except ValueError:
                print(
                    f"[IGNORADO] Não foi possível descobrir o ID do aeroporto "
                    f"para {empresa}/{aeroporto_pasta}/{token}"
                )
                continue
        else:
            aeroporto_id = int(ids_aeroporto.iloc[0])

        pasta_base = Path(empresa) / str(aeroporto_id) / token

        # GOLD: séries diárias e diagnóstico consolidado por servidor.
        datas = sorted({
            data.isoformat()
            for data in df["TimeStamp"].dt.tz_convert("America/Sao_Paulo").dt.date
        })
        for data_local in datas:
            mascara = (
                df["TimeStamp"]
                .dt.tz_convert("America/Sao_Paulo")
                .dt.date.astype(str)
                == data_local
            )
            df_dia = df.loc[mascara].copy()
            serie = series_for_day(
                df_dia,
                aeroporto=aeroporto_id,
                servidor=token,
                date_local=data_local,
            )
            salvar_json(
                gold_root / "series" / pasta_base / f"{data_local}.json",
                serie,
            )

            ultima_coleta = df_dia["TimeStamp"].max()
            referencia_ms = int(
                ultima_coleta.tz_convert("UTC").timestamp() * 1000
            )
            diagnostico = diagnostico_from_series(serie, referencia_ms)
            salvar_json(
                gold_root / "diagnostico" / pasta_base.parent / f"{token}.json",
                diagnostico,
            )

        # GOLD: snapshot atual e payload consumido pelo serviço Java.
        salvar_json(
            gold_root / "atual" / pasta_base.parent / f"{token}.json",
            atual_from_df(df),
        )
        salvar_json(
            gold_root / "java-alertas" / f"{token}.json",
            java_alertas_from_df(df, token),
        )

        # GOLD: processos mais recentes do servidor, quando disponíveis.
        processos = _carregar_processos(
            silver_root, empresa, aeroporto_pasta, token
        )
        if processos is not None:
            salvar_json(
                gold_root / "processos" / pasta_base.parent / f"{token}.json",
                processos_from_list(processos),
            )

        processados += 1
        print(
            f"[SILVER -> GOLD] {empresa}/{aeroporto_pasta}/{token} "
            f"({len(arquivos)} arquivo(s), {len(df)} registro(s))"
        )

    print(f"Servidores processados para Gold: {processados}/{len(grupos)}")
    return processados


def main():
    parser = argparse.ArgumentParser(
        description="Executa a ETL Montech localmente, sem AWS ou MySQL."
    )
    parser.add_argument(
        "--bronze",
        type=Path,
        default=PASTA_PROJETO / "bronze",
        help="Pasta de entrada Bronze (padrão: ./bronze).",
    )
    parser.add_argument(
        "--silver",
        type=Path,
        default=PASTA_PROJETO / "silver",
        help="Pasta de saída/entrada Silver (padrão: ./silver).",
    )
    parser.add_argument(
        "--gold",
        type=Path,
        default=PASTA_PROJETO / "gold",
        help="Pasta de saída Gold (padrão: ./gold).",
    )
    parser.add_argument(
        "--etapa",
        choices=("todas", "bronze-silver", "silver-gold"),
        default="todas",
        help="Etapa que será executada (padrão: todas).",
    )
    args = parser.parse_args()

    bronze_root = args.bronze.resolve()
    silver_root = args.silver.resolve()
    gold_root = args.gold.resolve()

    print("\n========================================")
    print("       ETL MONTECH - MODO LOCAL")
    print("========================================")
    print(f"Bronze: {bronze_root}")
    print(f"Silver: {silver_root}")
    print(f"Gold:   {gold_root}\n")

    if args.etapa in ("todas", "bronze-silver"):
        if not bronze_root.exists():
            parser.error(f"A pasta Bronze não existe: {bronze_root}")
        silver_root.mkdir(parents=True, exist_ok=True)
        executar_bronze_para_silver(bronze_root, silver_root)

    if args.etapa in ("todas", "silver-gold"):
        if not silver_root.exists():
            parser.error(f"A pasta Silver não existe: {silver_root}")
        gold_root.mkdir(parents=True, exist_ok=True)
        executar_silver_para_gold(silver_root, gold_root)

    print("\nETL local finalizada.")


if __name__ == "__main__":
    main()
