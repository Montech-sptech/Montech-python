import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from etl_chamados_local import tratar_chamados_bronze_local
from lambda_bronze2silver import s3 as b2s_s3_client
from lambda_silver2gold import s3 as s2g_s3_client
from simular_java_local import PREFIXO_BRONZE


def _evento(evento, dt_inicio, dt_fim=None):
    fechado = evento == "FECHADO"
    dt_evento = dt_fim if fechado else dt_inicio
    return {
        "versao": 1,
        "evento": evento,
        "chaveJira": "LOGS-1",
        "linkJira": "https://jira-simulado.local/browse/LOGS-1",
        "idChamado": 1,
        "statusChamado": evento,
        "tipoChamado": "PROGRESSIVO",
        "titulo": "Alerta crítico - CPU",
        "descricao": "CPU: 95.00 % (atenção >= 70.0 | crítico >= 90.0)",
        "idEmpresa": 2,
        "idAeroporto": 1,
        "codigoAeroporto": "AAA",
        "nomeAeroporto": "Aeroporto",
        "idServidor": 7,
        "token": "TKN",
        "nomeServidor": "Servidor",
        "idServidorComponente": 101,
        "nomeCodigo": "UsoCPU_Geral",
        "nomeComponente": "CPU",
        "unidadeMedida": "%",
        "valorMedido": 95.0,
        "limiteAtencao": 70.0,
        "limiteCritico": 90.0,
        "dtInicio": dt_inicio,
        "dtFim": dt_fim if fechado else None,
        "dtEvento": dt_evento,
    }


def _bronze_path(root, event):
    dt_evento = datetime.fromtimestamp(
        event["dtEvento"] / 1000,
        tz=timezone.utc,
    ).astimezone(ZoneInfo("America/Sao_Paulo"))
    directory = (
        root
        / PREFIXO_BRONZE
        / str(event["idEmpresa"])
        / str(event["idAeroporto"])
        / "chamados"
        / event["token"]
        / dt_evento.strftime("%d-%m-%Y")
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{event['chaveJira']}-{event['evento']}.json"
    path.write_text(
        json.dumps(event, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return path


def test_call_events_are_treated_locally_without_creating_aws_clients(
    tmp_path,
):
    assert b2s_s3_client is None
    assert s2g_s3_client is None

    dt_inicio = 1_800_000_000_000
    dt_fim = dt_inicio + 3 * 60 * 60 * 1000
    bronze_root = tmp_path / "bronze"
    arquivos = [
        _bronze_path(
            bronze_root,
            _evento("ABERTO", dt_inicio),
        ),
        _bronze_path(
            bronze_root,
            _evento("FECHADO", dt_inicio, dt_fim),
        ),
    ]

    silver_root = tmp_path / "silver"
    gold_root = tmp_path / "gold"
    resultados = tratar_chamados_bronze_local(
        arquivos,
        silver_root,
        gold_root,
    )

    silver_files = list(
        (silver_root / "2" / "1" / "chamados" / "TKN").rglob("*.json")
    )
    assert len(silver_files) == 2
    assert len(resultados) == 2
    assert resultados[0] == resultados[1]

    gold_path = (
        gold_root
        / "chamados"
        / "2"
        / "1"
        / "TKN"
        / "LOGS-1.json"
    )
    gold_event = json.loads(gold_path.read_text(encoding="utf-8"))
    assert gold_event["statusChamado"] == "FECHADO"
    assert gold_event["tipoChamado"] == "PROGRESSIVO"
    assert gold_event["dtFim"] == dt_fim
    assert gold_event["reincidente"] is False
