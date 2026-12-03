import json
from datetime import datetime, timedelta

import pandas as pd
import pytest

import etl_local


def _write_silver_minute(silver_root, minute, cpu_value):
    date_folder = minute.strftime("%d-%m-%Y")
    filename = (
        f"TKN-{minute:%Y-%m-%d-%H-%M}-components.csv"
    )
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
        timestamp = minute + timedelta(seconds=offset)
        rows.append({
            "TimeStamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "IdAeroporto": 1,
            "UsoCPU_Geral": cpu_value + offset / 10,
            "UsoRAM": 70,
            "original_records": 6,
            "partial_minute": False,
        })
    pd.DataFrame(rows).to_csv(path, sep=";", index=False, encoding="utf-8")
    return path


def _write_existing_series(gold_root, data):
    path = (
        gold_root
        / "series"
        / "1"
        / "1"
        / "TKN"
        / f"{data.isoformat()}.json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    return path


def test_silver_to_gold_retains_seven_series_days_and_archives_java_history(
    tmp_path,
):
    silver_root = tmp_path / "silver"
    gold_root = tmp_path / "gold"
    first_day = datetime(2026, 12, 1, 12)

    for day_offset in range(8):
        _write_silver_minute(
            silver_root,
            first_day + timedelta(days=day_offset),
            cpu_value=10 + day_offset,
        )

    stale_java_snapshot = (
        gold_root
        / "java-alertas-historico"
        / "TKN"
        / "2026-08-31"
        / "1790000000000.json"
    )
    stale_java_snapshot.parent.mkdir(parents=True, exist_ok=True)
    stale_java_snapshot.write_text("{}", encoding="utf-8")
    retained_java_snapshot = (
        gold_root
        / "java-alertas-historico"
        / "TKN"
        / "2026-09-10"
        / "1789000000000.json"
    )
    retained_java_snapshot.parent.mkdir(parents=True, exist_ok=True)
    retained_java_snapshot.write_text("{}", encoding="utf-8")

    assert etl_local.executar_silver_para_gold(silver_root, gold_root) == 1

    series_dir = gold_root / "series" / "1" / "1" / "TKN"
    assert sorted(path.stem for path in series_dir.glob("*.json")) == [
        "2026-12-02",
        "2026-12-03",
        "2026-12-04",
        "2026-12-05",
        "2026-12-06",
        "2026-12-07",
        "2026-12-08",
    ]

    java_history_dir = gold_root / "java-alertas-historico" / "TKN"
    snapshots = sorted(java_history_dir.rglob("*.json"))
    assert len(snapshots) == 9
    assert not stale_java_snapshot.exists()
    assert retained_java_snapshot.exists()

    latest = json.loads(
        (gold_root / "java-alertas" / "TKN.json").read_text(
            encoding="utf-8"
        )
    )
    assert latest["token"] == "TKN"
    assert latest["ate"] == max(
        int(path.stem) for path in snapshots
    )
    assert latest["leituras"] == 6
    assert latest["valores"]["UsoCPU_Geral"] == pytest.approx(19.5)

    newest_history = (
        java_history_dir
        / "2026-12-08"
        / f"{latest['ate']}.json"
    )
    assert json.loads(newest_history.read_text(encoding="utf-8")) == latest


def test_cleanup_waits_until_all_gold_files_are_written(tmp_path, monkeypatch):
    silver_root = tmp_path / "silver"
    gold_root = tmp_path / "gold"
    _write_silver_minute(
        silver_root,
        datetime(2026, 12, 8, 12),
        cpu_value=20,
    )

    old_series_files = [
        _write_existing_series(
            gold_root,
            datetime(2026, 11, 24).date() + timedelta(days=offset),
        )
        for offset in range(7)
    ]

    save_json = etl_local.salvar_json

    def fail_before_java_archive(path, content):
        if "java-alertas-historico" in path.parts:
            raise OSError("simulated archive write failure")
        save_json(path, content)

    monkeypatch.setattr(etl_local, "salvar_json", fail_before_java_archive)

    with pytest.raises(OSError, match="simulated archive write failure"):
        etl_local.executar_silver_para_gold(silver_root, gold_root)

    assert all(path.exists() for path in old_series_files)
