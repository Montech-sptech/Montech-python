import os
import json
from urllib.parse import unquote_plus
from datetime import datetime, timedelta
import pytz
from tempfile import NamedTemporaryFile
import boto3
import tempfile as _tmp

from etl_silver2gold import (
    parse_silver_csv,
    series_for_day,
    diagnostico_from_series,
    atual_from_df,
    processos_from_list,
    # java-alertas: funcao para gerar o JSON consumido pelo serviço Java
    java_alertas_from_df,
)

s3 = None


def _get_s3_client():
    global s3
    if s3 is None:
        s3 = boto3.client('s3')
    return s3


def _safe_json_dumps(obj):
    # convert numpy types via default=str would produce strings; instead ensure Python types
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode('utf-8')


def identificar_destino(chave, prefixo_silver):
    partes = chave.split('/')
    # expected: PREFIXO_SILVER/empresa/aeroporto/token/data/filename
    if len(partes) < 6 or partes[0] != prefixo_silver:
        raise ValueError(f'Caminho fora do padrão: {chave}')
    _, empresa, aeroporto, token, data = partes[:5]
    return empresa, aeroporto, token, data


def _is_components_key(key: str) -> bool:
    """Retorna True se a chave S3 parece ser um arquivo de components (CSV).

    Considera components quando a chave terminar com 'components.csv' (case-insensitive).
    """
    if not isinstance(key, str):
        return False
    return key.lower().endswith('components.csv')


def _s3_get_json(bucket, key):
    s3_client = _get_s3_client()
    try:
        resp = s3_client.get_object(Bucket=bucket, Key=key)
    except s3_client.exceptions.NoSuchKey:
        return None
    data = resp['Body'].read()
    return json.loads(data.decode('utf-8'))


def _s3_put_json(bucket, key, obj):
    body = _safe_json_dumps(obj)
    _get_s3_client().put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType='application/json; charset=utf-8',
    )


def process_chamado_silver_local(silver_path: str, silver_root: str, gold_root: str):
    """Processa um arquivo de chamado em disco (silver) e grava o gold correspondente.

    Retorna (ok: bool, path_or_msg).
    """

    try:
        with open(silver_path, 'r', encoding='utf-8') as f:
            ev = json.load(f)
    except Exception as e:
        return False, f'erro leitura silver json: {e}'

    evento = str(ev.get('evento','')).upper()
    chave = ev.get('chaveJira')
    token = ev.get('token')
    empresa = ev.get('idEmpresa')
    aeroporto = ev.get('idAeroporto')

    if not chave or not token or not empresa or not aeroporto:
        return False, 'campo obrigatorio ausente'

    rel = f"chamados/{empresa}/{aeroporto}/{token}/{chave}.json"
    gold_path = os.path.join(gold_root, rel)
    os.makedirs(os.path.dirname(gold_path), exist_ok=True)

    def compute_reincidente(this_dtInicio_ms, idServComp):
        tz = pytz.timezone('America/Sao_Paulo')
        this_dt = datetime.fromtimestamp(this_dtInicio_ms/1000.0, tz=pytz.UTC).astimezone(tz)
        date0 = this_dt.date()
        date1 = (this_dt - timedelta(days=1)).date()
        for d in (date0, date1):
            date_str = d.strftime('%d-%m-%Y')
            prefix_dir = os.path.join(silver_root, str(empresa), str(aeroporto), 'chamados', str(token), date_str)
            if not os.path.isdir(prefix_dir):
                continue
            for fname in os.listdir(prefix_dir):
                if not fname.endswith('-ABERTO.json'):
                    continue
                try:
                    with open(os.path.join(prefix_dir, fname), 'r', encoding='utf-8') as f:
                        o = json.load(f)
                except Exception:
                    continue
                if o.get('idServidorComponente') != idServComp:
                    continue
                if o.get('chaveJira') == chave:
                    continue
                dt = o.get('dtInicio')
                if dt is None:
                    continue
                if int(dt) >= int(this_dtInicio_ms) - 24*3600*1000 and int(dt) < int(this_dtInicio_ms):
                    return True
        return False

    existing = None
    if os.path.exists(gold_path):
        try:
            with open(gold_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        except Exception:
            existing = None

    base = {k:v for k,v in ev.items() if k not in ('evento','dtEvento')}
    try:
        idServComp = int(ev.get('idServidorComponente')) if ev.get('idServidorComponente') is not None else None
    except Exception:
        idServComp = None

    dtInicio = ev.get('dtInicio')
    if dtInicio is None:
        return False, 'dtInicio ausente'

    if evento == 'ABERTO':
        if existing and existing.get('statusChamado','').upper() == 'FECHADO':
            return True, gold_path
        reinc = compute_reincidente(dtInicio, idServComp)
        base['reincidente'] = bool(reinc)
        base['statusChamado'] = 'ABERTO'
        base['dtFim'] = None
        with open(gold_path, 'w', encoding='utf-8') as f:
            json.dump(base, f, ensure_ascii=False)
        return True, gold_path

    elif evento == 'FECHADO':
        if existing and 'reincidente' in existing:
            base['reincidente'] = existing['reincidente']
        else:
            base['reincidente'] = compute_reincidente(dtInicio, idServComp)
        base['statusChamado'] = 'FECHADO'
        base['dtFim'] = ev.get('dtFim')
        with open(gold_path, 'w', encoding='utf-8') as f:
            json.dump(base, f, ensure_ascii=False)
        return True, gold_path

    else:
        return False, 'evento invalido'


def lambda_handler(event, context):
    s3_client = _get_s3_client()
    bucket_env = os.environ['NOME_BUCKET']
    prefixo_silver = os.environ['PREFIXO_SILVER'].strip('/')
    prefixo_gold = os.environ['PREFIXO_GOLD'].strip('/')

    records = event.get('Records', [])
    results = []

    for r in records:
        if r.get('eventSource') != 'aws:s3' or not r.get('eventName', '').startswith('ObjectCreated:'):
            continue
        bucket = r['s3']['bucket']['name']
        key = unquote_plus(r['s3']['object']['key'])
        if bucket != bucket_env:
            raise ValueError('Bucket mismatch')

        # process only silver prefix
        try:
            empresa, aeroporto, token, data = identificar_destino(key, prefixo_silver)
        except ValueError:
            continue

        # download silver csv to memory
        resp = s3_client.get_object(Bucket=bucket, Key=key)
        content = resp['Body'].read()
        # write to temp file-like buffer for parse_silver_csv
        with NamedTemporaryFile(delete=False, suffix='.csv') as tmp:
            tmp.write(content)
            tmp_path = tmp.name

        parts = key.split('/')
        # If this is a chamado JSON, process via chamado handler
        if len(parts) > 3 and parts[3] == 'chamados' and key.lower().endswith('.json'):
            # write to dedicated silver/gold temp roots
            silver_root = os.path.join(_tmp.gettempdir(), '02-silver')
            gold_root = os.path.join(_tmp.gettempdir(), '03-gold')
            os.makedirs(silver_root, exist_ok=True)
            os.makedirs(gold_root, exist_ok=True)
            ok, out = process_chamado_silver_local(tmp_path, silver_root, gold_root)
            if ok and out:
                # upload gold file to S3 under PREFIXO_GOLD
                rel = os.path.relpath(out, gold_root).replace('\\', '/')
                dest_key = f"{prefixo_gold}/{rel}"
                _s3_put_json(bucket, dest_key, json.loads(open(out, 'r', encoding='utf-8').read()))
            else:
                print(f"Falha ao processar chamado silver {key}: {out}")
            results.append({'silver': key})
            continue

        if not _is_components_key(key):
            results.append({'silver': key, 'skipped': 'not_components_csv'})
            continue

        df = parse_silver_csv(tmp_path)

        # for every local date in df, update series file
        dates = sorted({d.isoformat() for d in df['TimeStamp'].dt.tz_convert('America/Sao_Paulo').dt.date})
        for date_local in dates:
            # slice df for that local date
            mask = df['TimeStamp'].dt.tz_convert('America/Sao_Paulo').dt.date.astype(str) == date_local
            df_day = df[mask]
            series = series_for_day(df_day, aeroporto=aeroporto, servidor=token, date_local=date_local)

            # merge with existing series file if exists
            series_key = f"{prefixo_gold}/series/{empresa}/{aeroporto}/{token}/{date_local}.json"
            existing = None
            try:
                resp = s3_client.get_object(Bucket=bucket, Key=series_key)
            except Exception:
                existing = None
            else:
                existing = json.loads(resp['Body'].read().decode('utf-8'))

            if existing is None:
                merged = series
            else:
                # merge arrays per resource
                merged = existing.copy()
                merged_series = merged.get('series', {})
                for res, arr in series['series'].items():
                    if not arr:
                        continue
                    exist_arr = merged_series.get(res, []) or []
                    # ensure length
                    if len(exist_arr) < len(arr):
                        exist_arr.extend([None] * (len(arr) - len(exist_arr)))
                    for i, v in enumerate(arr):
                        if v is not None:
                            exist_arr[i] = v
                    merged_series[res] = exist_arr
                merged['series'] = merged_series

            # write merged series
            _s3_put_json(bucket, series_key, merged)

            # compute diagnostico using merged series and reference = last timestamp UTC ms
            last_ts = df_day['TimeStamp'].max()
            referencia_ms = int(last_ts.tz_convert('UTC').timestamp() * 1000)
            diagnostico = diagnostico_from_series(merged, referencia_ms)
            diag_key = f"{prefixo_gold}/diagnostico/{empresa}/{aeroporto}/{token}.json"
            _s3_put_json(bucket, diag_key, diagnostico)

        # atual snapshot (use full df, ultimaColeta is last ts)
        atual = atual_from_df(df)
        atual_key = f"{prefixo_gold}/atual/{empresa}/{aeroporto}/{token}.json"
        _s3_put_json(bucket, atual_key, atual)

        # java-alertas: gera apenas para arquivos de components (não para processos)
        try:
            if _is_components_key(key):
                java_obj = java_alertas_from_df(df, token)
                java_key = f"{prefixo_gold}/java-alertas/{token}.json"
                _s3_put_json(bucket, java_key, java_obj)
        except Exception as e:
            # registra o erro e continua sem interromper os demais artefatos
            print(f"Erro ao gerar java-alertas para {token}: {e}")

        # processes: try to read processes-silver JSON in same folder as components
        # Localiza o JSON de processos correspondente ao CSV de componentes
        proc_key_guess = key.replace('-components.csv', '-processos.json')
        try:
            resp = s3_client.get_object(Bucket=bucket, Key=proc_key_guess)
        except Exception:
            processes = None
        else:
            processes = json.loads(resp['Body'].read().decode('utf-8'))

        if processes:
            proc_obj = processos_from_list(processes)
            proc_key = f"{prefixo_gold}/processos/{empresa}/{aeroporto}/{token}.json"
            _s3_put_json(bucket, proc_key, proc_obj)

        results.append({'silver': key})

    return {'processed': len(results), 'details': results}
