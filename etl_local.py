"""
Execução local da ETL Montech.

Reutiliza as mesmas transformações usadas pelas Lambdas, mas lê e grava
diretamente nas pastas bronze/, silver/ e gold/. Não usa AWS; consulta o
MySQL somente para obter a referência de servidores e componentes ativos.
"""

import argparse
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from etl_bronze2silver import bronze_to_silver
from etl_chamados_local import tratar_chamados_bronze_local
from etl_silver2gold import (
    atual_from_df,
    diagnostico_from_series,
    java_alertas_from_df,
    parse_silver_csv,
    processos_from_list,
    series_for_day,
)
from simular_java_local import (
    COLUNAS_REFERENCIA,
    carregar_referencias,
    configuracao_do_ambiente,
    simular_java_local,
)


PASTA_PROJETO = Path(__file__).resolve().parent

CONSULTA_REFERENCIA_CHAMADOS = """
SELECT
    s.token AS token,
    s.idServidor AS idServidor,
    s.nomeServidor AS nomeServidor,
    a.idAeroporto AS idAeroporto,
    a.nome AS nomeAeroporto,
    a.codigoAeroporto AS codigoAeroporto,
    a.fkEmpresa AS idEmpresa,
    sc.idServidorComponente AS idServidorComponente,
    c.nomeComponente AS nomeComponente,
    c.nomeCodigo AS nomeCodigo,
    c.unidadeMedida AS unidadeMedida,
    sc.limiteAtencao AS limiteAtencao,
    sc.limiteCritico AS limiteCritico
FROM servidor AS s
INNER JOIN aeroporto AS a ON a.idAeroporto = s.fkAeroporto
INNER JOIN servidorcomponente AS sc ON sc.fkServidor = s.idServidor
INNER JOIN componente AS c ON c.idComponente = sc.fkComponente
WHERE s.statusAtividade = 1
  AND a.statusAtividade = 1
ORDER BY s.token, sc.idServidorComponente
"""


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
    caminho_temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=caminho.parent,
            prefix=f".{caminho.name}.",
            suffix=".tmp",
            delete=False,
        ) as arquivo:
            caminho_temporario = Path(arquivo.name)
            json.dump(
                normalizar(conteudo),
                arquivo,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(caminho_temporario, caminho)
        caminho_temporario = None
    finally:
        if caminho_temporario is not None and caminho_temporario.exists():
            caminho_temporario.unlink()


def exportar_referencia_chamados(caminho: Path) -> int:
    """Consulta componentes ativos no MySQL e grava o CSV de referência."""
    import mysql.connector

    variaveis_obrigatorias = (
        "DB_HOST",
        "DB_USER",
        "DB_PASSWORD",
        "DB_NAME",
    )
    ausentes = [
        nome for nome in variaveis_obrigatorias
        if not os.environ.get(nome, "").strip()
    ]
    if ausentes:
        raise ValueError(
            "Variáveis MySQL ausentes no .env: " + ", ".join(ausentes)
        )

    try:
        porta = int(os.environ.get("DB_PORT", "3306"))
    except ValueError as erro:
        raise ValueError("DB_PORT deve ser um inteiro.") from erro
    if not 1 <= porta <= 65535:
        raise ValueError("DB_PORT deve estar entre 1 e 65535.")

    conexao = None
    try:
        conexao = mysql.connector.connect(
            host=os.environ["DB_HOST"].strip(),
            user=os.environ["DB_USER"].strip(),
            password=os.environ["DB_PASSWORD"],
            database=os.environ["DB_NAME"].strip(),
            port=porta,
            connection_timeout=10,
        )
        cursor = conexao.cursor(dictionary=True)
        try:
            cursor.execute(CONSULTA_REFERENCIA_CHAMADOS)
            registros = cursor.fetchall()
        finally:
            cursor.close()
    except mysql.connector.Error:
        raise RuntimeError(
            "Não foi possível consultar os componentes no MySQL. "
            "Confira DB_HOST, DB_USER, DB_PASSWORD, DB_NAME e a conectividade."
        ) from None
    finally:
        if conexao is not None:
            conexao.close()

    if not registros:
        raise ValueError(
            "A consulta MySQL não encontrou componentes de servidores "
            "ativos em aeroportos ativos."
        )

    tabela = pd.DataFrame(registros, columns=COLUNAS_REFERENCIA)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho_temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=caminho.parent,
            prefix=f".{caminho.name}.",
            suffix=".tmp",
            delete=False,
        ) as arquivo:
            caminho_temporario = Path(arquivo.name)
        tabela.to_csv(
            caminho_temporario,
            sep=";",
            index=False,
            encoding="utf-8",
        )
        os.replace(caminho_temporario, caminho)
        caminho_temporario = None
    finally:
        if caminho_temporario is not None and caminho_temporario.exists():
            caminho_temporario.unlink()

    print(
        f"[REFERÊNCIA MYSQL] {len(tabela)} componente(s) ativo(s) "
        f"exportado(s) para {caminho}"
    )
    return len(tabela)


def preparar_referencia_chamados(
    caminho: Path,
    atualizar: bool = False,
) -> int:
    """Reutiliza a referência local ou atualiza-a pelo MySQL."""
    if caminho.is_file() and not atualizar:
        try:
            referencias = carregar_referencias(caminho)
            if not referencias:
                raise ValueError("o CSV não contém componentes.")
        except ValueError as erro:
            print(
                f"[AVISO] Referência local inválida ({erro}); "
                "tentando atualizar pelo MySQL."
            )
        else:
            print(
                f"[REFERÊNCIA LOCAL] Reutilizando {len(referencias)} "
                f"componente(s) de {caminho}. "
                "Use --atualizar-referencia para atualizar."
            )
            return len(referencias)

    try:
        return exportar_referencia_chamados(caminho)
    except (RuntimeError, ValueError) as erro:
        if caminho.is_file():
            try:
                referencias = carregar_referencias(caminho)
                if not referencias:
                    raise ValueError("o CSV não contém componentes.")
            except ValueError as erro_cache:
                raise RuntimeError(
                    "Não foi possível atualizar a referência pelo MySQL "
                    f"({erro}); o CSV local também é inválido ({erro_cache})."
                ) from erro

            print(
                f"[AVISO] Não foi possível atualizar a referência pelo "
                f"MySQL ({erro}); reutilizando o cache com "
                f"{len(referencias)} componente(s): {caminho}"
            )
            return len(referencias)
        raise


def _data_iso(nome: str):
    try:
        return datetime.strptime(nome, "%Y-%m-%d").date()
    except ValueError:
        return None


def _limpar_series_antigas(pasta_series: Path, dias: int = 7) -> int:
    """Mantém as séries dentro da janela dos últimos dias disponíveis."""
    arquivos_datados = []
    for arquivo in pasta_series.glob("*.json"):
        data_arquivo = _data_iso(arquivo.stem)
        if data_arquivo is not None:
            arquivos_datados.append((data_arquivo, arquivo))

    if not arquivos_datados:
        return 0

    data_referencia = max(data for data, _ in arquivos_datados)
    limite = data_referencia - timedelta(days=dias - 1)
    removidos = 0
    for data_arquivo, arquivo in arquivos_datados:
        if data_arquivo < limite:
            arquivo.unlink()
            removidos += 1
    return removidos


def _limpar_historico_java(pasta_historico: Path, dias: int = 90) -> int:
    """Remove snapshots Java anteriores à janela de datas disponível."""
    arquivos_datados = []
    if not pasta_historico.exists():
        return 0

    for pasta_data in pasta_historico.iterdir():
        if not pasta_data.is_dir():
            continue
        data_arquivo = _data_iso(pasta_data.name)
        if data_arquivo is None:
            continue
        for arquivo in pasta_data.glob("*.json"):
            arquivos_datados.append((data_arquivo, arquivo, pasta_data))

    if not arquivos_datados:
        return 0

    data_referencia = max(data for data, _, _ in arquivos_datados)
    limite = data_referencia - timedelta(days=dias - 1)
    removidos = 0
    pastas_antigas = set()
    for data_arquivo, arquivo, pasta_data in arquivos_datados:
        if data_arquivo < limite:
            arquivo.unlink()
            removidos += 1
            pastas_antigas.add(pasta_data)

    for pasta_data in pastas_antigas:
        if not any(pasta_data.iterdir()):
            pasta_data.rmdir()
    return removidos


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
    """Gera artefatos Gold locais e o histórico de snapshots consumido pelo Java."""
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

        # GOLD: séries diárias.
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

            # GOLD: diagnóstico atualizado com a última data disponível.
            if data_local != datas[-1]:
                continue
            ultima_coleta = df_dia["TimeStamp"].max()
            referencia_ms = int(
                ultima_coleta.tz_convert("UTC").timestamp() * 1000
            )
            diagnostico = diagnostico_from_series(serie, referencia_ms)
            salvar_json(
                gold_root / "diagnostico" / pasta_base.parent / f"{token}.json",
                diagnostico,
            )

        # GOLD: snapshot atual.
        salvar_json(
            gold_root / "atual" / pasta_base.parent / f"{token}.json",
            atual_from_df(df),
        )

        # O Java recebe um snapshot por minuto no arquivo histórico e mantém
        # o arquivo fixo como atalho para o snapshot mais recente.
        snapshots_java = []
        for _, df_minuto in df.groupby(df["TimeStamp"].dt.floor("min"), sort=True):
            snapshot = java_alertas_from_df(df_minuto, token)
            data_local = (
                df_minuto["TimeStamp"]
                .max()
                .tz_convert("America/Sao_Paulo")
                .date()
                .isoformat()
            )
            salvar_json(
                gold_root
                / "java-alertas-historico"
                / token
                / data_local
                / f"{snapshot['ate']}.json",
                snapshot,
            )
            snapshots_java.append(snapshot)

        snapshot_atual = max(snapshots_java, key=lambda item: item["ate"])
        salvar_json(
            gold_root / "java-alertas" / f"{token}.json",
            snapshot_atual,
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

        series_removidas = _limpar_series_antigas(
            gold_root / "series" / pasta_base,
        )
        historico_java_removido = _limpar_historico_java(
            gold_root / "java-alertas-historico" / token,
        )

        processados += 1
        print(
            f"[SILVER -> GOLD] {empresa}/{aeroporto_pasta}/{token} "
            f"({len(arquivos)} arquivo(s), {len(df)} registro(s))"
        )
        if series_removidas:
            print(f"  Séries antigas removidas: {series_removidas}")
        if historico_java_removido:
            print(f"  Snapshots Java antigos removidos: {historico_java_removido}")

    print(f"Servidores processados para Gold: {processados}/{len(grupos)}")
    return processados


def main():
    load_dotenv(dotenv_path=PASTA_PROJETO / ".env")

    parser = argparse.ArgumentParser(
        description=(
            "Executa a ETL Montech localmente, sem AWS; consulta o MySQL "
            "somente para obter a referência de servidores e componentes."
        )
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
    parser.add_argument(
        "--atualizar-referencia",
        action="store_true",
        help=(
            "Atualiza a referência de servidores e componentes pelo MySQL; "
            "se falhar, reutiliza um CSV local válido."
        ),
    )
    args = parser.parse_args()

    bronze_root = args.bronze.resolve()
    silver_root = args.silver.resolve()
    gold_root = args.gold.resolve()
    caminho_referencia = None
    config_simulacao = None

    if args.etapa in ("todas", "silver-gold"):
        caminho_configurado = os.environ.get(
            "CSV_REFERENCIA_CHAMADOS",
            "",
        ).strip()
        if not caminho_configurado:
            parser.error(
                "Defina CSV_REFERENCIA_CHAMADOS no arquivo .env "
                "para executar a fase local de chamados."
            )
        caminho_referencia = Path(caminho_configurado).expanduser()
        if not caminho_referencia.is_absolute():
            caminho_referencia = PASTA_PROJETO / caminho_referencia
        caminho_referencia = caminho_referencia.resolve()
        try:
            config_simulacao = configuracao_do_ambiente()
        except ValueError as erro:
            parser.error(str(erro))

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
        servidores_processados = executar_silver_para_gold(
            silver_root,
            gold_root,
        )
        if servidores_processados or args.atualizar_referencia:
            try:
                preparar_referencia_chamados(
                    caminho_referencia,
                    atualizar=args.atualizar_referencia,
                )
            except (RuntimeError, ValueError) as erro:
                parser.error(str(erro))
        if servidores_processados:
            arquivos_chamados = simular_java_local(
                gold_root / "java-alertas-historico",
                caminho_referencia,
                bronze_root,
                config_simulacao,
            )
            tratar_chamados_bronze_local(
                arquivos_chamados,
                silver_root,
                gold_root,
            )
        else:
            print(
                "[JAVA SIMULADO] Sem histórico de componentes para processar."
            )

    print("\nETL local finalizada.")


if __name__ == "__main__":
    main()
