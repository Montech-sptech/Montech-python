
"""Regression for the Gold series timestamp conversion (Pandas >= 2.0)."""

import json

import pandas as pd
import pytest

from etl_silver2gold import atual_from_df, diagnostico_from_series, series_for_day


@pytest.mark.parametrize('unit', ['ns', 'us', 'ms'])
@pytest.mark.parametrize('aware', [False, True])
def test_series_preserves_positions_and_diagnostic(unit, aware):
    stamps = pd.DatetimeIndex([
        '2026-11-28 21:24:20',
        '2026-11-28 21:24:30',
        '2026-11-28 21:24:50'
    ]).as_unit(unit)

    if aware:
        stamps = stamps.tz_localize('America/Sao_Paulo')

    df = pd.DataFrame({
        'TimeStamp': stamps,
        'UsoCPU_Geral': [5., 7., 9.],
        'UsoRAM': [92., 93., 94.],
        'UsoDisco': [16., 16., 16.]
    })

    assert df['TimeStamp'].dt.unit == unit

    series = series_for_day(
        df, 1, 'test-server', '2026-11-28'
    )

    assert series['inicio'] == 1795834800000
    assert series['passoMs'] == 10_000

    assert series['series']['cpu'][7706:7710] == [
        5., 7., None, 9.
    ]

    assert series['series']['ram'][7706:7710] == [
        92., 93., None, 94.
    ]

    assert series['series']['disco'][7706:7710] == [
        16., 16., None, 16.
    ]

    assert series['series']['temperatura'] == []

    assert set(series['series']) == {
        'cpu',
        'temperatura',
        'ram',
        'disco',
        'swap',
        'rede'
    }

    diag = diagnostico_from_series(
        series, 1795911890000
    )

    assert diag['recursos']['cpu']['resolucoes']['1min']['linhas'][-1] == pytest.approx(
        [1795911840000, 5.4, 7., 8.6, 9., 3]
    )

    json.dumps(series, allow_nan=False)
    json.dumps(diag, allow_nan=False)


@pytest.mark.parametrize('unit', ['ns', 'us', 'ms'])
def test_monitoring_snapshot_contract_unchanged(unit):
    stamps = pd.date_range(
        '2026-11-28 21:24:00',
        periods=6,
        freq='10s',
        tz='America/Sao_Paulo'
    ).as_unit(unit)

    df = pd.DataFrame({
        'TimeStamp': stamps,
        'UsoCPU_Geral': [10, 20, 30, 40, 50, 60],
        'UsoRAM': [92] * 6,
        'UsoDisco': [16] * 6,
        'Swap_In': [0] * 6,
        'Rede_Bytes_Enviados_MB_s': [1] * 6,
        'Rede_Bytes_Recebidos_MB_s': [2] * 6
    })

    result = atual_from_df(df)

    assert set(result) == {
        'geradoEm',
        'ultimaColeta',
        'janelaMs',
        'leiturasNaJanela',
        'valores'
    }

    assert result['ultimaColeta'] == 1795911890000
    assert result['janelaMs'] == 60_000
    assert result['leiturasNaJanela'] == 6

    assert result['valores'] == {
        'cpu': 35.,
        'temperatura': None,
        'ram': 92.,
        'disco': 16.,
        'swap': 0.,
        'rede': 1.
    }

    json.dumps(result, allow_nan=False)
