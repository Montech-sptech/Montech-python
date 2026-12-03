import os
import json
import tempfile
from typing import Optional
from urllib.parse import unquote_plus

import boto3

from etl_bronze2silver import bronze_to_silver


def _is_chamados_key(key: str, prefixo_bronze: str) -> bool:
    """Detecta se a chave bronze pertence ao fluxo de chamados.

    Estrutura esperada: PREFIXO_BRONZE/{empresa}/{aeroporto}/chamados/{token}/{data}/file.json
    """
    partes = key.split('/')
    if len(partes) < 6:
        return False
    return (
        partes[0] == prefixo_bronze
        and partes[3] == 'chamados'
        and key.lower().endswith('.json')
    )


def process_chamado_bronze_local(
    path_bronze: str,
    silver_root: str,
    prefixo_bronze: Optional[str] = None,
):
    """Lê um arquivo JSON local (bronze) de chamado, valida e grava na pasta silver_root

    Retorna (ok: bool, message:str). Não levanta exceções em caso de dados inválidos.
    """
    try:
        with open(path_bronze, 'r', encoding='utf-8') as f:
            obj = json.load(f)
    except Exception as e:
        return False, f'erro leitura json: {e}'

    # validação mínima dos campos obrigatórios
    evento = obj.get('evento')
    versao = obj.get('versao')
    chaveJira = obj.get('chaveJira')
    token = obj.get('token')
    idEmpresa = obj.get('idEmpresa')
    idAeroporto = obj.get('idAeroporto')
    idServidorComponente = obj.get('idServidorComponente')
    nomeCodigo = obj.get('nomeCodigo')
    tipoChamado = obj.get('tipoChamado')
    dtInicio = obj.get('dtInicio')

    # required check depending on event
    if None in (versao, evento, chaveJira, token, idEmpresa, idAeroporto, idServidorComponente, nomeCodigo, tipoChamado, dtInicio):
        return False, 'campo obrigatorio ausente'

    obj = {k: (v.strip() if isinstance(v, str) else v) for k, v in obj.items()}
    obj['evento'] = str(obj['evento']).upper()
    obj['tipoChamado'] = str(obj['tipoChamado']).upper()
    if 'statusChamado' in obj:
        obj['statusChamado'] = str(obj['statusChamado']).upper()
    # garantir coerencia: evento prevalece sobre statusChamado
    obj['statusChamado'] = obj['evento']

    # aceitar tipos conhecidos: ATENCAO, CRITICO e PROGRESSIVO (progressão de ATENCAO->CRITICO)
    if obj['tipoChamado'] not in ('ATENCAO', 'CRITICO', 'PROGRESSIVO'):
        return False, 'tipoChamado invalido'

    # evento must be ABERTO or FECHADO
    if obj['evento'] not in ('ABERTO', 'FECHADO'):
        return False, 'evento invalido'

    # if FECHADO, dtFim must be present
    if obj['evento'] == 'FECHADO' and obj.get('dtFim') is None:
        return False, 'dtFim ausente para FECHADO'

    # consistency: dtFim >= dtInicio
    if obj.get('dtFim') is not None:
        try:
            if int(obj['dtFim']) < int(obj['dtInicio']):
                return False, 'dtFim < dtInicio'
        except Exception:
            return False, 'dtFim/dtInicio invalidos'

    # verify path matches content; reconstruct silver path
    # path_bronze expected to have pattern .../chamados/{token}/{data}/{filename}
    parts = os.path.normpath(path_bronze).replace('\\','/').split('/')
    # find index of '01-bronze'
    prefixo_bronze = prefixo_bronze or os.environ.get(
        'PREFIXO_BRONZE',
        '01-bronze',
    )
    try:
        idx = parts.index(prefixo_bronze)
    except ValueError:
        idx = 0
    # ensure enough parts
    if len(parts) <= idx + 5:
        return False, 'caminho bronze invalido'
    empresa = parts[idx+1]
    aeroporto = parts[idx+2]
    chamados_lit = parts[idx+3]
    token_path = parts[idx+4]

    if chamados_lit != 'chamados':
        return False, 'nao é chamado'

    # if content disagrees with path, prefer path and log warning by returning message
    if int(idEmpresa) != int(empresa) if str(idEmpresa).isdigit() else False:
        obj['idEmpresa'] = int(empresa) if empresa.isdigit() else obj['idEmpresa']
    if int(idAeroporto) != int(aeroporto) if str(idAeroporto).isdigit() else False:
        obj['idAeroporto'] = int(aeroporto) if aeroporto.isdigit() else obj['idAeroporto']
    if obj.get('token') != token_path:
        obj['token'] = token_path

    # ensure numeric conversions
    for fld in ('idEmpresa','idAeroporto','idServidorComponente','idChamado'):
        if fld in obj:
            try:
                obj[fld] = int(obj[fld])
            except Exception:
                obj[fld] = None

    for fld in ('valorMedido','limiteAtencao','limiteCritico'):
        if fld in obj:
            try:
                obj[fld] = None if obj[fld] is None else float(obj[fld])
            except Exception:
                obj[fld] = None

    # times as ints
    for fld in ('dtInicio','dtFim','dtEvento'):
        if fld in obj:
            try:
                obj[fld] = None if obj[fld] is None else int(obj[fld])
            except Exception:
                obj[fld] = None

    # write to silver path: replace prefix
    # compute relative path after PREFIXO_BRONZE
    dest_path = os.path.join(silver_root, '/'.join(parts[idx+1:]))
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with open(dest_path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)

    return True, dest_path

s3 = None


def _get_s3_client():
    global s3
    if s3 is None:
        s3 = boto3.client('s3')
    return s3


def _upload_file(local_path, bucket, key):
    with open(local_path, 'rb') as f:
        _get_s3_client().put_object(
            Bucket=bucket,
            Key=key,
            Body=f.read(),
            ContentType='application/octet-stream',
        )


def identificar_destino(chave):
    partes = chave.split('/')
    if len(partes) < 6 or partes[0] != os.environ.get('PREFIXO_BRONZE', '01-bronze'):
        raise ValueError(f'Caminho fora do padrão: {chave}')
    _, empresa, aeroporto, token, _ = partes[:5]
    return empresa, aeroporto, token


def lambda_handler(event, context):
    s3_client = _get_s3_client()
    bucket_env = os.environ['NOME_BUCKET']
    prefixo_silver = os.environ['PREFIXO_SILVER'].strip('/')

    records = event.get('Records', [])
    results = []

    for r in records:
        if r.get('eventSource') != 'aws:s3' or not r.get('eventName', '').startswith('ObjectCreated:'):
            continue
        bucket = r['s3']['bucket']['name']
        key = unquote_plus(r['s3']['object']['key'])
        if bucket != bucket_env:
            raise ValueError('Bucket mismatch')

        identificar_destino(key)

        # download bronze object to /tmp, preserving the S3 key path so
        # bronze_to_silver can reconstruct the same prefix structure.
        parts = key.split('/')
        local_br = os.path.join(tempfile.gettempdir(), *parts)
        os.makedirs(os.path.dirname(local_br), exist_ok=True)
        obj = s3_client.get_object(Bucket=bucket, Key=key)
        with open(local_br, 'wb') as f:
            f.write(obj['Body'].read())

        # run bronze_to_silver OR process chamado depending on path
        silver_root = os.path.join(tempfile.gettempdir(), '02-silver')
        os.makedirs(silver_root, exist_ok=True)

        uploaded = []
        # if this is a chamado JSON, process via the chamado handler
        if _is_chamados_key(key, os.environ.get('PREFIXO_BRONZE', '01-bronze')):
            ok, dest = process_chamado_bronze_local(local_br, silver_root)
            if ok and dest:
                rel = os.path.relpath(dest, silver_root).replace('\\', '/')
                dest_key = f"{prefixo_silver}/{rel}"
                _upload_file(dest, bucket, dest_key)
                uploaded.append(dest_key)
            else:
                # invalid chamado: log message and continue
                print(f"Chamado inválido {key}: {dest}")
        else:
            out = bronze_to_silver(local_br, silver_root=silver_root)
            # upload produced silver files to S3 under PREFIXO_SILVER
            rel_root = silver_root
            for path in out.values():
                if path is None:
                    continue
                rel = os.path.relpath(path, rel_root).replace('\\', '/')
                dest_key = f"{prefixo_silver}/{rel}"
                _upload_file(path, bucket, dest_key)
                uploaded.append(dest_key)

        results.append({'bronze': key, 'uploaded': uploaded})

    return {'processed': len(results), 'details': results}
