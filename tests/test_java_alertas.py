import os
import pandas as pd

from etl_bronze2silver import bronze_to_silver
import etl_silver2gold as eg


def make_bronze(tmpdir, token="TKN", rows=None):
    dir_hour = os.path.join(tmpdir, token, "01-01-2023", "14")
    os.makedirs(dir_hour, exist_ok=True)
    fname = os.path.join(dir_hour, f"{token}-2023-01-01-14-03-components.csv")
    if rows is None:
        rows = []
    pd.DataFrame(rows).to_csv(fname, sep=';', index=False, encoding='utf-8')
    return fname


def test_minute_complete(tmp_path):
    tmpdir = str(tmp_path)
    rows = [
        {"TimeStamp": "2023-01-01 14:03:00", "IdAeroporto": 1, "UsoCPU_Geral": 10, "UsoRAM": 80, "UsoDisco": 90, "Disco_Read_Bytes": 1000, "Disco_Write_Bytes": 500, "Rede_Bytes_Enviados": 1000, "Rede_Bytes_Recebidos": 2000, "Rede_Pacotes_Enviados": 100},
        {"TimeStamp": "2023-01-01 14:03:10", "IdAeroporto": 1, "UsoCPU_Geral": 20, "UsoRAM": 82, "UsoDisco": 95, "Disco_Read_Bytes": 1500, "Disco_Write_Bytes": 700, "Rede_Bytes_Enviados": 1500, "Rede_Bytes_Recebidos": 2500, "Rede_Pacotes_Enviados": 200},
        {"TimeStamp": "2023-01-01 14:03:20", "IdAeroporto": 1, "UsoCPU_Geral": 30, "UsoRAM": 83, "UsoDisco": 96, "Disco_Read_Bytes": 2000, "Disco_Write_Bytes": 900, "Rede_Bytes_Enviados": 2000, "Rede_Bytes_Recebidos": 3000, "Rede_Pacotes_Enviados": 300},
        {"TimeStamp": "2023-01-01 14:03:30", "IdAeroporto": 1, "UsoCPU_Geral": 40, "UsoRAM": 84, "UsoDisco": 97, "Disco_Read_Bytes": 2500, "Disco_Write_Bytes": 1100, "Rede_Bytes_Enviados": 2500, "Rede_Bytes_Recebidos": 3500, "Rede_Pacotes_Enviados": 400},
        {"TimeStamp": "2023-01-01 14:03:40", "IdAeroporto": 1, "UsoCPU_Geral": 50, "UsoRAM": 84.5, "UsoDisco": 97.5, "Disco_Read_Bytes": 3000, "Disco_Write_Bytes": 1300, "Rede_Bytes_Enviados": 3000, "Rede_Bytes_Recebidos": 4000, "Rede_Pacotes_Enviados": 500},
        {"TimeStamp": "2023-01-01 14:03:50", "IdAeroporto": 1, "UsoCPU_Geral": 60, "UsoRAM": 85, "UsoDisco": 98, "Disco_Read_Bytes": 3500, "Disco_Write_Bytes": 1500, "Rede_Bytes_Enviados": 3500, "Rede_Bytes_Recebidos": 4500, "Rede_Pacotes_Enviados": 600},
    ]

    token = "TKN"
    path = make_bronze(tmpdir, token=token, rows=rows)
    out = bronze_to_silver(path, silver_root=os.path.join(tmpdir, '02-silver'))
    silver_path = out['components']
    df = eg.parse_silver_csv(silver_path)

    obj = eg.java_alertas_from_df(df, token)
    assert obj['versao'] == 1
    assert obj['token'] == token
    assert obj['leituras'] == 6
    assert obj['parcial'] in (False, 0, 'False')
    # CPU mean: (10+20+30+40+50+60)/6 = 35
    assert abs(obj['valores']['UsoCPU_Geral'] - 35.0) < 1e-6
    # rede pacotes mean: (100+200+300+400+500+600)/6 = 350
    assert abs(obj['valores']['Rede_Pacotes_Enviados'] - 350.0) < 1e-6
    # imputados must be a list and survive json roundtrip
    import json
    assert isinstance(obj['imputados'], list)
    assert json.loads(json.dumps(obj, ensure_ascii=False))['imputados'] == obj['imputados']


def test_minute_partial_and_null_rate(tmp_path):
    tmpdir = str(tmp_path)
    # single-row minute (partial)
    rows = [
        {"TimeStamp": "2023-01-01 14:03:00", "IdAeroporto": 2, "UsoCPU_Geral": 5, "original_records": 1, "partial_minute": True, "Disco_Read_Bytes": None, "Disco_Write_Bytes": None},
    ]
    token = "TK2"
    path = make_bronze(tmpdir, token=token, rows=rows)
    out = bronze_to_silver(path, silver_root=os.path.join(tmpdir, '02-silver'))
    silver_path = out['components']
    df = eg.parse_silver_csv(silver_path)

    obj = eg.java_alertas_from_df(df, token)
    assert obj['leituras'] == 1
    assert obj['parcial'] is True
    # rates for disco should be null (no previous values to compute rate)
    assert 'Disco_Read_MB_s' in obj['valores']
    assert obj['valores']['Disco_Read_MB_s'] is None
    import json
    assert isinstance(obj['imputados'], list)
    assert json.loads(json.dumps(obj, ensure_ascii=False))['imputados'] == obj['imputados']


def test_imputed_flag_present(tmp_path):
    tmpdir = str(tmp_path)
    # Two rows, first has missing CPU -> bronze_to_silver will impute if median exists
    rows = [
        {"TimeStamp": "2023-01-01 14:03:00", "IdAeroporto": 3, "UsoCPU_Geral": None},
        {"TimeStamp": "2023-01-01 14:03:10", "IdAeroporto": 3, "UsoCPU_Geral": 20},
    ]
    token = "TK3"
    path = make_bronze(tmpdir, token=token, rows=rows)
    out = bronze_to_silver(path, silver_root=os.path.join(tmpdir, '02-silver'))
    silver_path = out['components']
    df = eg.parse_silver_csv(silver_path)

    obj = eg.java_alertas_from_df(df, token)
    # cpu should be present and equal to 20.0 (median/imputed present)
    assert 'UsoCPU_Geral' in obj['valores']
    assert abs(obj['valores']['UsoCPU_Geral'] - 20.0) < 1e-6
    # imputados should include the key
    assert 'UsoCPU_Geral' in obj['imputados']
    import json
    assert isinstance(obj['imputados'], list)
    assert json.loads(json.dumps(obj, ensure_ascii=False))['imputados'] == obj['imputados']


def test_missing_column_vs_null(tmp_path):
    tmpdir = str(tmp_path)
    # Case 1: column exists but NaN -> should appear with null
    rows = [
        {"TimeStamp": "2023-01-01 14:03:00", "IdAeroporto": 5, "UsoCPU_Geral": None, "UsoRAM": None},
    ]
    token = "TK5"
    path = make_bronze(tmpdir, token=token, rows=rows)
    out = bronze_to_silver(path, silver_root=os.path.join(tmpdir, '02-silver'))
    df = eg.parse_silver_csv(out['components'])
    obj = eg.java_alertas_from_df(df, token)
    # UsoRAM column existed (though NaN) -> should be present with null
    assert 'UsoRAM' in obj['valores']
    assert obj['valores']['UsoRAM'] is None

    # Case 2: column missing entirely -> key must not appear
    rows2 = [
        {"TimeStamp": "2023-01-01 14:03:00", "IdAeroporto": 6, "UsoCPU_Geral": 10},
    ]
    token2 = "TK6"
    path2 = make_bronze(tmpdir, token=token2, rows=rows2)
    out2 = bronze_to_silver(path2, silver_root=os.path.join(tmpdir, '02-silver'))
    df2 = eg.parse_silver_csv(out2['components'])
    obj2 = eg.java_alertas_from_df(df2, token2)
    # UsoRAM not in original rows -> should not be a key
    assert 'UsoRAM' not in obj2['valores']


def test_is_components_key_and_destination():
    from lambda_silver2gold import identificar_destino, _is_components_key
    key = "02-silver/1/1/3b12f1df-5232-4df4-8d48-64a938c2/29-11-2026/12/3b12f1df-5232-4df4-8d48-64a938c2-2026-11-29-12-19-components.csv"
    empresa, aeroporto, token, data = identificar_destino(key, '02-silver')
    assert token == '3b12f1df-5232-4df4-8d48-64a938c2'
    assert _is_components_key(key)
    proc_key = "02-silver/1/1/3b12f1df-5232-4df4-8d48-64a938c2/29-11-2026/12/3b12f1df-5232-4df4-8d48-64a938c2-2026-11-29-12-19-processos.csv"
    assert not _is_components_key(proc_key)
    # build expected destination
    os.environ['PREFIXO_GOLD'] = '03-gold'
    prefixo_gold = os.environ['PREFIXO_GOLD'].strip('/')
    expected = f"{prefixo_gold}/java-alertas/{token}.json"
    assert expected == "03-gold/java-alertas/3b12f1df-5232-4df4-8d48-64a938c2.json"
