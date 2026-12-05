import hashlib
import json
from datetime import datetime, timezone

import pandas as pd

from simular_java_local import (
    ConfiguracaoSimulacao,
    simular_java_local,
)


BASE_ATE = 1_800_000_000_000


def _referencia_csv(path, limite_atencao=70, limite_critico=90):
    row = {
        "token": "TKN",
        "idServidor": 7,
        "nomeServidor": "Servidor",
        "idAeroporto": 1,
        "nomeAeroporto": "Aeroporto",
        "codigoAeroporto": "AAA",
        "idEmpresa": 2,
        "idServidorComponente": 101,
        "nomeComponente": "CPU",
        "nomeCodigo": "UsoCPU_Geral",
        "unidadeMedida": "%",
        "limiteAtencao": limite_atencao,
        "limiteCritico": limite_critico,
    }
    pd.DataFrame([row]).to_csv(path, sep=";", index=False, encoding="utf-8")
    return path


def _snapshot(ate, valor=80, imputados=None, campo="UsoCPU_Geral"):
    return {
        "token": "TKN",
        "ate": ate,
        "leituras": 6,
        "parcial": False,
        "valores": {campo: valor},
        "imputados": imputados or [],
    }


def _run(tmp_path, snapshots, config=None, limits=(70, 90)):
    history_root = tmp_path / "gold" / "java-alertas-historico"
    token_root = history_root / "TKN"
    token_root.mkdir(parents=True, exist_ok=True)
    for index, snapshot in enumerate(snapshots):
        date_folder = datetime.fromtimestamp(
            snapshot["ate"] / 1000,
            tz=timezone.utc,
        ).strftime("%Y-%m-%d")
        folder = token_root / date_folder
        folder.mkdir(parents=True, exist_ok=True)
        # File names intentionally do not sort by timestamp.
        path = folder / f"snapshot-{len(snapshots) - index:04d}.json"
        path.write_text(
            json.dumps(snapshot, ensure_ascii=False),
            encoding="utf-8",
        )

    reference = _referencia_csv(
        tmp_path / "referencia.csv",
        limite_atencao=limits[0],
        limite_critico=limits[1],
    )
    bronze_root = tmp_path / "bronze"
    config = config or ConfiguracaoSimulacao()
    files = simular_java_local(
        history_root,
        reference,
        bronze_root,
        config,
    )
    payloads = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in files
    ]
    return files, payloads, bronze_root


def _records(values):
    return [
        _snapshot(BASE_ATE + minute * 60_000, value)
        for minute, value in enumerate(values)
    ]


def test_requires_five_consecutive_attention_records(tmp_path):
    files, _, _ = _run(tmp_path, _records([80, 80, 80, 80]))
    assert files == []

    files, payloads, _ = _run(
        tmp_path,
        _records([80, 80, 80, 80, 80]),
    )
    assert len(files) == 1
    assert payloads[0]["dtInicio"] == BASE_ATE + 4 * 60_000
    assert payloads[0]["tipoChamado"] == "ATENCAO"


def test_null_and_imputed_records_do_not_count_or_reset(tmp_path):
    snapshots = [
        _snapshot(BASE_ATE, 80),
        _snapshot(BASE_ATE + 60_000, 80),
        _snapshot(BASE_ATE + 120_000, None),
        _snapshot(BASE_ATE + 180_000, 80, ["UsoCPU_Geral"]),
        _snapshot(BASE_ATE + 240_000, 80),
        _snapshot(BASE_ATE + 300_000, 80),
        _snapshot(BASE_ATE + 360_000, 80),
    ]
    files, payloads, _ = _run(tmp_path, snapshots)
    assert len(files) == 1
    assert payloads[0]["dtInicio"] == BASE_ATE + 360_000


def test_gap_resets_sustained_counter(tmp_path):
    snapshots = [
        _snapshot(BASE_ATE + minute * 60_000, 80)
        for minute in range(4)
    ]
    snapshots.extend(
        _snapshot(BASE_ATE + minute * 60_000, 80)
        for minute in range(5, 9)
    )
    files, _, _ = _run(tmp_path, snapshots)
    assert files == []

    snapshots.append(_snapshot(BASE_ATE + 9 * 60_000, 80))
    files, payloads, _ = _run(tmp_path, snapshots)
    assert len(files) == 1
    assert payloads[0]["dtInicio"] == BASE_ATE + 9 * 60_000


def test_below_threshold_resets_sustained_counter(tmp_path):
    values = [80, 80, 10, 80, 80, 80, 80]
    files, _, _ = _run(tmp_path, _records(values))
    assert files == []

    files, payloads, _ = _run(tmp_path, _records(values + [80]))
    assert len(files) == 1
    assert payloads[0]["dtInicio"] == BASE_ATE + 7 * 60_000


def test_attention_to_critical_evolves_same_call(tmp_path):
    files, payloads, _ = _run(
        tmp_path,
        _records([80, 80, 80, 80, 80, 95, 95, 95, 95, 95]),
    )
    assert len(files) == 1
    assert payloads[0]["tipoChamado"] == "PROGRESSIVO"
    assert payloads[0]["dtInicio"] == BASE_ATE + 4 * 60_000
    assert payloads[0]["valorMedido"] == 95
    assert payloads[0]["titulo"].startswith("Alerta crítico")
    assert payloads[0]["evento"] == "ABERTO"


def test_critical_returning_to_attention_does_not_downgrade(tmp_path):
    files, payloads, _ = _run(
        tmp_path,
        _records([95, 95, 95, 95, 95, 80]),
    )
    assert len(files) == 1
    assert payloads[0]["tipoChamado"] == "CRITICO"
    assert payloads[0]["valorMedido"] == 95


def test_direct_critical_opens_as_critical(tmp_path):
    files, payloads, _ = _run(tmp_path, _records([95] * 5))
    assert len(files) == 1
    assert payloads[0]["tipoChamado"] == "CRITICO"
    assert payloads[0]["titulo"].startswith("Alerta crítico")


def test_null_limits_do_not_alert(tmp_path):
    files, _, _ = _run(
        tmp_path,
        _records([100] * 10),
        limits=(None, None),
    )
    assert files == []


def test_simulated_closure_is_deterministic_and_reopens_next_minute(
    tmp_path,
):
    snapshots = [
        _snapshot(BASE_ATE + minute * 60_000, 95)
        for minute in range(6 * 60 + 10)
    ]
    config = ConfiguracaoSimulacao(
        simular_fechamento=True,
        fechamento_min_h=2,
        fechamento_max_h=5,
        semente_fechamento="teste",
    )
    first_files, first_payloads, _ = _run(tmp_path, snapshots, config)
    first_hashes = {
        path.relative_to(tmp_path).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in first_files
    }

    second_files, second_payloads, _ = _run(tmp_path, snapshots, config)
    second_hashes = {
        path.relative_to(tmp_path).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in second_files
    }
    assert first_hashes == second_hashes
    assert first_payloads == second_payloads

    fechados = [item for item in first_payloads if item["evento"] == "FECHADO"]
    abertos = [item for item in first_payloads if item["evento"] == "ABERTO"]
    assert fechados
    primeiro_fechado = min(fechados, key=lambda item: item["dtFim"])
    assert BASE_ATE + 4 * 60_000 + 2 * 60 * 60 * 1000 <= primeiro_fechado["dtFim"]
    assert primeiro_fechado["dtFim"] <= (
        BASE_ATE + 4 * 60_000 + 5 * 60 * 60 * 1000
    )
    novo_aberto = next(
        item
        for item in abertos
        if item["dtInicio"] > primeiro_fechado["dtInicio"]
    )
    assert novo_aberto["dtInicio"] == primeiro_fechado["dtFim"] + 60_000


def test_open_call_without_reached_close_time_has_no_closed_file(tmp_path):
    snapshots = [
        _snapshot(BASE_ATE + minute * 60_000, 95)
        for minute in range(3 * 60)
    ]
    config = ConfiguracaoSimulacao(
        simular_fechamento=True,
        fechamento_min_h=5,
        fechamento_max_h=5,
    )
    files, payloads, _ = _run(tmp_path, snapshots, config)
    assert len(files) == 1
    assert payloads[0]["evento"] == "ABERTO"
    assert payloads[0]["dtFim"] is None


def test_generated_json_is_compact_and_has_exact_field_order(tmp_path):
    files, payloads, _ = _run(tmp_path, _records([80] * 5))
    assert len(files) == 1
    assert list(payloads[0]) == [
        "versao",
        "evento",
        "chaveJira",
        "linkJira",
        "idChamado",
        "statusChamado",
        "tipoChamado",
        "titulo",
        "descricao",
        "idEmpresa",
        "idAeroporto",
        "codigoAeroporto",
        "nomeAeroporto",
        "idServidor",
        "token",
        "nomeServidor",
        "idServidorComponente",
        "nomeCodigo",
        "nomeComponente",
        "unidadeMedida",
        "valorMedido",
        "limiteAtencao",
        "limiteCritico",
        "dtInicio",
        "dtFim",
        "dtEvento",
    ]
    contents = files[0].read_text(encoding="utf-8")
    assert contents == json.dumps(
        payloads[0],
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert "Atenção" in contents
