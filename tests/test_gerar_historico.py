from datetime import date, datetime

from gerar_historico import Servidor, gerar_arquivo_servidor_dia


def test_historico_usa_ids_de_empresa_e_aeroporto_no_caminho(tmp_path):
    servidor = Servidor(
        id_servidor=1,
        token="TOKEN-01",
        nome="Servidor de teste",
        id_empresa=321,
        empresa="Empresa de teste",
        id_aeroporto=654,
        aeroporto="AER",
        componentes=[
            {
                "codigo": "UsoCPU_Geral",
                "atencao": 70.0,
                "critico": 90.0,
            }
        ],
    )

    linhas, arquivos = gerar_arquivo_servidor_dia(
        servidor=servidor,
        dia=date(2026, 1, 1),
        pasta_saida=tmp_path,
        feriados={},
        seed=123,
        estados={},
        agendas={"UsoCPU_Geral": []},
        inicio_historico=datetime(2026, 1, 1),
    )

    relativo = arquivos[0].relative_to(tmp_path / "bronze")
    assert relativo.parts[:3] == ("321", "654", "TOKEN-01")
    assert len(arquivos) == 1440
    assert linhas == 8640
