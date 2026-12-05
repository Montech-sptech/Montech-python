"""Trata localmente os JSONs de chamados simulados no caminho Bronze."""

import json
from pathlib import Path
from typing import List, Tuple

from lambda_bronze2silver import process_chamado_bronze_local
from lambda_silver2gold import process_chamado_silver_local
from simular_java_local import PREFIXO_BRONZE


def _evento_para_ordenacao(caminho: Path) -> Tuple[int, int, str]:
    try:
        with caminho.open("r", encoding="utf-8") as arquivo:
            evento = json.load(arquivo)
    except (OSError, json.JSONDecodeError) as erro:
        raise ValueError(
            f"Não foi possível ler o chamado Bronze {caminho}: {erro}"
        ) from erro

    dt_evento = evento.get("dtEvento")
    if isinstance(dt_evento, bool):
        raise ValueError(f"dtEvento inválido no chamado {caminho}")
    try:
        dt_evento = int(dt_evento)
    except (TypeError, ValueError) as erro:
        raise ValueError(f"dtEvento inválido no chamado {caminho}") from erro
    prioridade_evento = 0 if evento.get("evento") == "ABERTO" else 1
    return dt_evento, prioridade_evento, str(evento.get("chaveJira", ""))


def tratar_chamados_bronze_local(
    arquivos_bronze: List[Path],
    raiz_silver: Path,
    raiz_gold: Path,
) -> List[Path]:
    """Converte os chamados Bronze em Silver e aplica o tratamento Gold existente."""
    if not arquivos_bronze:
        print("[CHAMADOS LOCAL] Nenhum arquivo Bronze para tratar.")
        return []

    ordenados = sorted(
        arquivos_bronze,
        key=_evento_para_ordenacao,
    )
    arquivos_silver = []
    for arquivo_bronze in ordenados:
        ok, resultado = process_chamado_bronze_local(
            str(arquivo_bronze),
            str(raiz_silver),
            prefixo_bronze=PREFIXO_BRONZE,
        )
        if not ok:
            raise ValueError(
                f"Falha ao tratar chamado Bronze {arquivo_bronze}: {resultado}"
            )
        arquivos_silver.append((arquivo_bronze, Path(resultado)))

    # Todos os eventos já estão na Silver para que a regra existente de
    # reincidência possa consultar o histórico completo antes de gerar o Gold.
    resultados_gold = []
    for arquivo_bronze, arquivo_silver in arquivos_silver:
        ok, resultado = process_chamado_silver_local(
            str(arquivo_silver),
            str(raiz_silver),
            str(raiz_gold),
        )
        if not ok:
            raise ValueError(
                f"Falha ao tratar chamado Silver {arquivo_bronze}: {resultado}"
            )
        resultados_gold.append(Path(resultado))

    print(
        f"[CHAMADOS LOCAL] {len(arquivos_bronze)} evento(s) Bronze tratado(s); "
        f"{len(resultados_gold)} arquivo(s) Gold atualizado(s)."
    )
    return resultados_gold
