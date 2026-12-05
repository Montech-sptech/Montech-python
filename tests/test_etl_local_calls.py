import json
import sys
from datetime import datetime, timedelta

import pandas as pd
import mysql.connector

import etl_local


def _write_silver_minute(silver_root, minute):
    date_folder = minute.strftime("%d-%m-%Y")
    filename = f"TKN-{minute:%Y-%m-%d-%H-%M}-components.csv"
    path = (
        silver_root
        / "1"
        / "1"
        / "TKN"
        / date_folder
        / minute.strftime("%H")
        / filename
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for offset in range(0, 60, 10):
        rows.append({
            "TimeStamp": (minute + timedelta(seconds=offset)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "IdAeroporto": 1,
            "UsoCPU_Geral": 95,
            "original_records": 6,
            "partial_minute": False,
        })
    pd.DataFrame(rows).to_csv(
        path,
        sep=";",
        index=False,
        encoding="utf-8",
    )


def test_etl_local_generates_and_processes_simulated_calls_in_one_run(
    tmp_path,
    monkeypatch,
):
    silver_root = tmp_path / "silver"
    gold_root = tmp_path / "gold"
    bronze_root = tmp_path / "bronze"
    reference_path = tmp_path / "referencia.csv"
    reference = {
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
        "limiteAtencao": 70,
        "limiteCritico": 90,
    }
    pd.DataFrame([reference]).to_csv(
        reference_path,
        sep=";",
        index=False,
        encoding="utf-8",
    )

    start = datetime(2026, 12, 8, 12)
    for minute_offset in range(5):
        _write_silver_minute(
            silver_root,
            start + timedelta(minutes=minute_offset),
        )

    configuracao = {
        "CSV_REFERENCIA_CHAMADOS": str(reference_path),
        "MINUTOS_PARA_ALERTAR": "5",
        "TOLERANCIA_REGISTROS_MS": "90000",
        "FUSO_HORARIO": "America/Sao_Paulo",
        "SIMULAR_FECHAMENTO": "false",
        "FECHAMENTO_MIN_H": "2",
        "FECHAMENTO_MAX_H": "5",
        "SEMENTE_FECHAMENTO": "0",
        "BASE_LINK_JIRA": "https://jira-simulado.local",
    }
    for nome, valor in configuracao.items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "etl_local.py",
            "--etapa",
            "silver-gold",
            "--bronze",
            str(bronze_root),
            "--silver",
            str(silver_root),
            "--gold",
            str(gold_root),
        ],
    )
    def referencia_ja_gerada(caminho):
        assert caminho.is_file()
        return len(reference)

    monkeypatch.setattr(
        etl_local,
        "exportar_referencia_chamados",
        referencia_ja_gerada,
    )

    etl_local.main()

    history = list(
        (gold_root / "java-alertas-historico" / "TKN").rglob("*.json")
    )
    assert len(history) == 5

    bronze_calls = list(
        (
            bronze_root
            / "01-bronze"
            / "2"
            / "1"
            / "chamados"
            / "TKN"
        ).rglob("*.json")
    )
    assert len(bronze_calls) == 1
    bronze_payload = json.loads(
        bronze_calls[0].read_text(encoding="utf-8")
    )
    assert bronze_payload["evento"] == "ABERTO"
    assert bronze_payload["tipoChamado"] == "CRITICO"

    gold_call = (
        gold_root
        / "chamados"
        / "2"
        / "1"
        / "TKN"
        / "LOGS-1.json"
    )
    gold_payload = json.loads(gold_call.read_text(encoding="utf-8"))
    assert gold_payload["statusChamado"] == "ABERTO"
    assert gold_payload["reincidente"] is False


def test_mysql_reference_export_matches_simulator_csv_contract(
    tmp_path,
    monkeypatch,
):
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
        "limiteAtencao": 70.0,
        "limiteCritico": 90.0,
    }

    class Cursor:
        closed = False

        def execute(self, query):
            assert "s.statusAtividade = 1" in query
            assert "a.statusAtividade = 1" in query

        def fetchall(self):
            return [row]

        def close(self):
            self.closed = True

    class Connection:
        closed = False

        def __init__(self):
            self.test_cursor = Cursor()

        def cursor(self, dictionary=False):
            assert dictionary is True
            return self.test_cursor

        def close(self):
            self.closed = True

    connection = Connection()

    def connect(**kwargs):
        assert kwargs["database"] == "montech_test"
        assert kwargs["port"] == 3306
        return connection

    monkeypatch.setattr(mysql.connector, "connect", connect)
    monkeypatch.setenv("DB_HOST", "db.example")
    monkeypatch.setenv("DB_USER", "etl")
    monkeypatch.setenv("DB_PASSWORD", "test-only")
    monkeypatch.setenv("DB_NAME", "montech_test")
    monkeypatch.delenv("DB_PORT", raising=False)

    output = tmp_path / "referencia_chamados.csv"
    assert etl_local.exportar_referencia_chamados(output) == 1

    exported = pd.read_csv(output, sep=";", dtype=str)
    assert list(exported.columns) == list(etl_local.COLUNAS_REFERENCIA)
    assert exported.iloc[0]["token"] == "TKN"
    assert exported.iloc[0]["limiteAtencao"] == "70.0"
    assert connection.test_cursor.closed
    assert connection.closed
