import os
import json
from datetime import datetime, timedelta, timezone

from lambda_bronze2silver import process_chamado_bronze_local
from lambda_silver2gold import process_chamado_silver_local


def make_bronze_file(tmpdir, empresa='1', aeroporto='1', token='TKN', date_str=None, chave='LOGS-1', evento='ABERTO', content=None):
    if date_str is None:
        date_str = datetime.now().strftime('%d-%m-%Y')
    dirp = os.path.join(tmpdir, '01-bronze', empresa, aeroporto, 'chamados', token, date_str)
    os.makedirs(dirp, exist_ok=True)
    fname = f"{chave}-{evento}.json"
    path = os.path.join(dirp, fname)
    if content is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        content = {
            'versao': 1,
            'evento': evento,
            'chaveJira': chave,
            'token': token,
            'idEmpresa': int(empresa),
            'idAeroporto': int(aeroporto),
            'idServidorComponente': 5,
            'nomeCodigo': 'UsoDisco',
            'tipoChamado': 'CRITICO',
            'statusChamado': evento,
            'dtInicio': now_ms,
            'dtFim': None if evento=='ABERTO' else now_ms,
            'dtEvento': now_ms,
        }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(content, f, ensure_ascii=False)
    return path


def test_b2s_valid_and_idempotent(tmp_path):
    tmpdir = str(tmp_path)
    path = make_bronze_file(tmpdir, token='TK1', chave='CH-1', evento='ABERTO')
    silver_root = os.path.join(tmpdir, '02-silver')
    ok, msg = process_chamado_bronze_local(path, silver_root)
    assert ok
    # process again idempotent
    ok2, msg2 = process_chamado_bronze_local(path, silver_root)
    assert ok2


def test_b2s_missing_field(tmp_path):
    tmpdir = str(tmp_path)
    # missing tipoChamado
    content = {
        'versao':1,'evento':'ABERTO','chaveJira':'CH-2','token':'TK2','idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','dtInicio':int(datetime.now(timezone.utc).timestamp()*1000)
    }
    path = make_bronze_file(tmpdir, token='TK2', chave='CH-2', evento='ABERTO', content=content)
    ok, msg = process_chamado_bronze_local(path, os.path.join(tmpdir,'02-silver'))
    assert not ok


def test_b2s_tipo_invalid_and_status_coercion(tmp_path):
    tmpdir = str(tmp_path)
    # invalid tipoChamado
    content = {
        'versao':1,'evento':'ABERTO','chaveJira':'CH-3','token':'TK3','idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','tipoChamado':'MAU','statusChamado':'FECHADO','dtInicio':int(datetime.now(timezone.utc).timestamp()*1000)
    }
    path = make_bronze_file(tmpdir, token='TK3', chave='CH-3', evento='ABERTO', content=content)
    ok, msg = process_chamado_bronze_local(path, os.path.join(tmpdir,'02-silver'))
    assert not ok


def test_reincidente_logic(tmp_path):
    tmpdir = str(tmp_path)
    silver_root = os.path.join(tmpdir, '02-silver')
    gold_root = os.path.join(tmpdir, '03-gold')
    empresa='1'; aeroporto='1'; token='TKR'

    # create previous ABERTO 23h59 earlier for same component
    now = datetime.now(timezone.utc)
    dt_prev = int((now - timedelta(hours=23, minutes=59)).timestamp()*1000)
    date_prev = (now - timedelta(hours=23, minutes=59)).astimezone().strftime('%d-%m-%Y')
    content_prev = {'versao':1,'evento':'ABERTO','chaveJira':'OLD-1','token':token,'idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','tipoChamado':'ATENCAO','statusChamado':'ABERTO','dtInicio':dt_prev,'dtEvento':dt_prev}
    dir_prev = os.path.join(tmpdir, '02-silver', empresa, aeroporto, 'chamados', token, date_prev)
    os.makedirs(dir_prev, exist_ok=True)
    with open(os.path.join(dir_prev, 'OLD-1-ABERTO.json'), 'w', encoding='utf-8') as f:
        json.dump(content_prev, f, ensure_ascii=False)

    # create current ABERTO
    dt_now = int(now.timestamp()*1000)
    date_now = now.astimezone().strftime('%d-%m-%Y')
    content_now = {'versao':1,'evento':'ABERTO','chaveJira':'NEW-1','token':token,'idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','tipoChamado':'ATENCAO','statusChamado':'ABERTO','dtInicio':dt_now,'dtEvento':dt_now}
    dir_now = os.path.join(tmpdir, '02-silver', empresa, aeroporto, 'chamados', token, date_now)
    os.makedirs(dir_now, exist_ok=True)
    cur_path = os.path.join(dir_now, 'NEW-1-ABERTO.json')
    with open(cur_path, 'w', encoding='utf-8') as f:
        json.dump(content_now, f, ensure_ascii=False)

    ok, out = process_chamado_silver_local(cur_path, os.path.join(tmpdir,'02-silver'), os.path.join(tmpdir,'03-gold'))
    assert ok
    # check gold
    gold_path = os.path.join(tmpdir, '03-gold', 'chamados', '1', '1', token, 'NEW-1.json')
    assert os.path.exists(gold_path)
    with open(gold_path, 'r', encoding='utf-8') as f:
        g = json.load(f)
    assert g.get('reincidente') is True


def test_reincidente_not_old(tmp_path):
    tmpdir = str(tmp_path)
    silver_root = os.path.join(tmpdir, '02-silver')
    gold_root = os.path.join(tmpdir, '03-gold')
    empresa='1'; aeroporto='1'; token='TKN'

    # previous 24h01 earlier -> should not count
    now = datetime.now(timezone.utc)
    dt_prev = int((now - timedelta(hours=24, minutes=1)).timestamp()*1000)
    date_prev = (now - timedelta(hours=24, minutes=1)).astimezone().strftime('%d-%m-%Y')
    content_prev = {'versao':1,'evento':'ABERTO','chaveJira':'OLD-2','token':token,'idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','tipoChamado':'ATENCAO','statusChamado':'ABERTO','dtInicio':dt_prev,'dtEvento':dt_prev}
    dir_prev = os.path.join(tmpdir, '02-silver', empresa, aeroporto, 'chamados', token, date_prev)
    os.makedirs(dir_prev, exist_ok=True)
    with open(os.path.join(dir_prev, 'OLD-2-ABERTO.json'), 'w', encoding='utf-8') as f:
        json.dump(content_prev, f, ensure_ascii=False)

    # current
    dt_now = int(now.timestamp()*1000)
    date_now = now.astimezone().strftime('%d-%m-%Y')
    content_now = {'versao':1,'evento':'ABERTO','chaveJira':'NEW-2','token':token,'idEmpresa':1,'idAeroporto':1,'idServidorComponente':5,'nomeCodigo':'UsoDisco','tipoChamado':'ATENCAO','statusChamado':'ABERTO','dtInicio':dt_now,'dtEvento':dt_now}
    dir_now = os.path.join(tmpdir, '02-silver', empresa, aeroporto, 'chamados', token, date_now)
    os.makedirs(dir_now, exist_ok=True)
    cur_path = os.path.join(dir_now, 'NEW-2-ABERTO.json')
    with open(cur_path, 'w', encoding='utf-8') as f:
        json.dump(content_now, f, ensure_ascii=False)

    ok, out = process_chamado_silver_local(cur_path, os.path.join(tmpdir,'02-silver'), os.path.join(tmpdir,'03-gold'))
    assert ok
    gold_path = os.path.join(tmpdir, '03-gold', 'chamados', '1', '1', token, 'NEW-2.json')
    with open(gold_path, 'r', encoding='utf-8') as f:
        g = json.load(f)
    assert g.get('reincidente') is False
