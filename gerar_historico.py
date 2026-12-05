"""Gera histórico sintético de métricas no formato CSV do Script_Extracao.py.

Por padrão, grava localmente em
<project>/bronze/{idEmpresa}/{idAeroporto}/{token}.
O envio ao S3 é opcional e exige --upload-s3 e confirmação explícita.
Este gerador produz métricas, não alertas nem chamados.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import math
import os
import random
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional

try:
    import mysql.connector
except ImportError:
    mysql = None
else:
    mysql = mysql.connector

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None
else:
    load_dotenv()


INTERVALO_SEGUNDOS = 10
REGISTROS_POR_MINUTO = 60 // INTERVALO_SEGUNDOS
MAX_DIAS = 60
REGIAO_PADRAO = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
PASTA_PROJETO = Path(__file__).resolve().parent
PROBABILIDADE_EPISODIO_POR_DIA = 0.25

COMPONENTES_CONHECIDOS = {
    "UsoCPU_Geral",
    "UsoRAM",
    "Swap_In",
    "Swap_Out",
    "UsoDisco",
    "Disco_Read_Bytes",
    "Disco_Write_Bytes",
    "Rede_Bytes_Enviados",
    "Rede_Bytes_Recebidos",
    "Rede_Pacotes_Enviados",
    "Rede_Pacotes_Recebidos",
    "Temperatura_CPU",
    "Qtd_Processos",
}

METRICAS_ALERTAVEIS = {
    "UsoCPU_Geral",
    "UsoRAM",
    "UsoDisco",
    "Temperatura_CPU",
    "Qtd_Processos",
}

# Incrementos sintéticos por registro de 10 segundos, em unidades brutas.
INCREMENTOS_CONTADORES = {
    "Swap_In": (0, 180_000),
    "Swap_Out": (0, 180_000),
    "Disco_Read_Bytes": (20_000, 2_500_000),
    "Disco_Write_Bytes": (10_000, 1_500_000),
    "Rede_Bytes_Enviados": (10_000, 1_800_000),
    "Rede_Bytes_Recebidos": (20_000, 2_500_000),
    "Rede_Pacotes_Enviados": (5, 900),
    "Rede_Pacotes_Recebidos": (5, 1_200),
}

FERIADOS_FIXOS = {
    (1, 1): "Confraternização Universal",
    (4, 21): "Tiradentes",
    (5, 1): "Dia do Trabalho",
    (9, 7): "Independência do Brasil",
    (10, 12): "Nossa Senhora Aparecida",
    (11, 2): "Finados",
    (11, 15): "Proclamação da República",
    (11, 20): "Dia Nacional de Zumbi e da Consciência Negra",
    (12, 25): "Natal",
}


@dataclass
class Servidor:
    id_servidor: int
    token: str
    nome: str
    id_empresa: int
    empresa: str
    id_aeroporto: int
    aeroporto: str
    componentes: list[dict] = field(default_factory=list)


def nome_seguro(valor: str) -> str:
    limpo = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(valor)).strip().rstrip(". ")
    return limpo or "sem_nome"


def hash_seed(partes) -> int:
    texto = "|".join(map(str, partes)).encode("utf-8")
    return int(hashlib.sha256(texto).hexdigest()[:16], 16)


def domingo_de_pascoa(ano: int) -> date:
    """Calcula a Páscoa pelo algoritmo gregoriano de Meeus/Jones/Butcher."""
    a = ano % 19
    b = ano // 100
    c = ano % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(ano, mes, dia)


def feriados_br(ano: int) -> dict[date, str]:
    feriados = {
        date(ano, mes, dia): nome
        for (mes, dia), nome in FERIADOS_FIXOS.items()
    }
    pascoa = domingo_de_pascoa(ano)
    feriados[pascoa - timedelta(days=48)] = "Carnaval (terça-feira)"
    feriados[pascoa - timedelta(days=47)] = "Carnaval (segunda-feira)"
    feriados[pascoa - timedelta(days=2)] = "Sexta-feira Santa"
    feriados[pascoa + timedelta(days=60)] = "Corpus Christi"
    return feriados


def calendario_feriados(inicio: date, fim: date) -> dict[date, str]:
    resultado = {}
    for ano in range(inicio.year, fim.year + 1):
        resultado.update(feriados_br(ano))
    return {dia: nome for dia, nome in resultado.items() if inicio <= dia <= fim}


def carregar_servidores() -> list[Servidor]:
    if mysql is None:
        raise RuntimeError(
            "Dependência ausente: mysql-connector-python. "
            "Instale-a com: pip install mysql-connector-python"
        )

    variaveis = ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME")
    ausentes = [nome for nome in variaveis if not os.getenv(nome)]
    if ausentes:
        raise RuntimeError(
            "Configure no .env as variáveis MySQL: " + ", ".join(ausentes)
        )

    conexao = mysql.connect(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME", "montech"),
    )
    try:
        cursor = conexao.cursor(dictionary=True)
        try:
            cursor.execute(
                """
                SELECT
                    s.idServidor,
                    s.token,
                    s.nomeServidor,
                    s.statusAtividade,
                    e.idEmpresa,
                    e.razaoSocial,
                    a.idAeroporto,
                    a.codigoAeroporto,
                    e.statusAtividade AS empresaAtiva,
                    c.idComponente,
                    c.nomeComponente,
                    c.nomeCodigo,
                    c.unidadeMedida,
                    sc.limiteAtencao,
                    sc.limiteCritico
                FROM servidor s
                JOIN aeroporto a ON a.idAeroporto = s.fkAeroporto
                JOIN empresa e ON e.idEmpresa = a.fkEmpresa
                JOIN servidorcomponente sc ON sc.fkServidor = s.idServidor
                JOIN componente c ON c.idComponente = sc.fkComponente
                WHERE s.statusAtividade = 1
                  AND a.statusAtividade = 1
                  AND e.statusAtividade = 1
                ORDER BY s.idServidor, c.idComponente
                """
            )
            linhas = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        conexao.close()

    servidores_por_id = {}
    for linha in linhas:
        id_servidor = linha["idServidor"]
        if id_servidor not in servidores_por_id:
            servidores_por_id[id_servidor] = Servidor(
                id_servidor=id_servidor,
                token=linha["token"],
                nome=linha["nomeServidor"],
                id_empresa=linha["idEmpresa"],
                empresa=linha["razaoSocial"],
                id_aeroporto=linha["idAeroporto"],
                aeroporto=linha["codigoAeroporto"],
            )

        servidores_por_id[id_servidor].componentes.append(
            {
                "id": linha["idComponente"],
                "nome": linha["nomeComponente"],
                "codigo": linha["nomeCodigo"],
                "unidade": linha["unidadeMedida"],
                "atencao": (
                    float(linha["limiteAtencao"])
                    if linha["limiteAtencao"] is not None
                    else None
                ),
                "critico": (
                    float(linha["limiteCritico"])
                    if linha["limiteCritico"] is not None
                    else None
                ),
            }
        )

    if not servidores_por_id:
        raise RuntimeError(
            "Nenhum servidor ativo com componentes vinculados foi encontrado."
        )
    return list(servidores_por_id.values())


def fator_movimento(instante: datetime, feriados: dict[date, str]) -> float:
    dia = instante.date()
    hora = instante.hour + instante.minute / 60
    dia_semana = instante.weekday()
    fator = 0.78
    fator += 0.12 * math.exp(-((hora - 8.0) / 2.2) ** 2)
    fator += 0.20 * math.exp(-((hora - 18.5) / 2.8) ** 2)
    fator += 0.07 * math.exp(-((hora - 12.5) / 3.0) ** 2)

    if dia_semana == 4:
        fator += 0.10 * math.exp(-((hora - 19.0) / 3.0) ** 2)
    if dia_semana == 6:
        fator += 0.13 * math.exp(-((hora - 19.0) / 2.7) ** 2)
    if dia_semana == 5:
        fator -= 0.04
    if dia_semana == 6:
        fator += 0.03
    if dia in feriados:
        fator += 0.08 * math.exp(-((hora - 17.5) / 3.5) ** 2)
    if dia + timedelta(days=1) in feriados:
        fator += 0.12 * math.exp(-((hora - 18.0) / 3.0) ** 2)
    return max(0.45, min(1.35, fator))


def gerar_agenda_episodios(
    servidor: Servidor,
    componente: dict,
    inicio: datetime,
    fim: datetime,
    rng: random.Random,
) -> list[dict]:
    atencao = componente["atencao"]
    critico = componente["critico"]
    if componente["codigo"] not in METRICAS_ALERTAVEIS:
        return []
    if atencao is None or critico is None or atencao <= 0 or critico <= atencao:
        return []

    total_dias = (fim.date() - inicio.date()).days + 1
    agenda = []
    ultimo_dia_com_episodio = None
    for deslocamento in range(total_dias):
        dia = inicio.date() + timedelta(days=deslocamento)
        if (
            ultimo_dia_com_episodio is not None
            and (dia - ultimo_dia_com_episodio).days <= 1
        ):
            continue
        if rng.random() >= PROBABILIDADE_EPISODIO_POR_DIA:
            continue

        hora = rng.choice([8, 12, 17, 18, 19, 20, 21])
        minuto = rng.choice([0, 10, 20, 30, 40, 50])
        comeco = datetime.combine(dia, time(hora, minuto))
        if comeco < inicio or comeco > fim:
            continue
        tipo = rng.choices(
            ("ATENCAO", "CRITICO", "PROGRESSIVO"),
            weights=(0.60, 0.25, 0.15),
            k=1,
        )[0]
        agenda.append(
            {
                "inicio": comeco,
                "duracao_min": rng.randint(12, 32),
                "tipo": tipo,
                "atencao": atencao,
                "critico": critico,
                "pico": rng.uniform(0.015, 0.06),
            }
        )
        ultimo_dia_com_episodio = dia
    return agenda


def valor_base(
    codigo: str,
    instante: datetime,
    feriados: dict[date, str],
    rng: random.Random,
    estado: dict,
) -> float:
    movimento = fator_movimento(instante, feriados)
    fase = (instante.hour * 3600 + instante.minute * 60 + instante.second) / 86400
    oscilacao = math.sin(2 * math.pi * fase - 0.8)

    if codigo == "UsoCPU_Geral":
        return max(3, min(96, 24 + 26 * movimento + 4 * oscilacao + rng.gauss(0, 2.8)))
    if codigo == "UsoRAM":
        return max(20, min(94, 47 + 13 * movimento + 2 * oscilacao + rng.gauss(0, 1)))
    if codigo == "UsoDisco":
        base = estado.setdefault("disco_base", rng.uniform(54, 72))
        dias = (instante.date() - estado["inicio"].date()).days
        return max(5, min(98, base + dias * rng.uniform(0.015, 0.045)))
    if codigo == "Temperatura_CPU":
        return max(28, min(96, 43 + 14 * movimento + rng.gauss(0, 1.8)))
    if codigo == "Qtd_Processos":
        return max(35, round(150 + 115 * movimento + rng.gauss(0, 15)))
    return 0.0


def aplicar_episodios(
    valor: float,
    instante: datetime,
    agenda: list[dict],
) -> float:
    for episodio in agenda:
        inicio = episodio["inicio"]
        fim = inicio + timedelta(minutes=episodio["duracao_min"])
        if not inicio <= instante <= fim:
            continue

        minutos = (instante - inicio).total_seconds() / 60
        duracao = episodio["duracao_min"]
        subida = min(1.0, minutos / 4.0)
        descida = min(1.0, max(0.0, (duracao - minutos) / 5.0))
        envelope = min(subida, descida)
        tipo = episodio["tipo"]
        atencao = episodio["atencao"]
        critico = episodio["critico"]

        if tipo == "ATENCAO":
            alvo = atencao + (critico - atencao) * 0.25
        elif tipo == "CRITICO":
            alvo = critico + max(1.0, (critico - atencao) * 0.08)
        elif minutos < 7:
            alvo = atencao + (critico - atencao) * 0.30
        else:
            alvo = critico + max(1.0, (critico - atencao) * 0.08)
        return max(valor, valor + (alvo - valor) * envelope)
    return valor


def limitar_valor(codigo: str, valor: float) -> float:
    if codigo in {"UsoCPU_Geral", "UsoRAM", "UsoDisco"}:
        return round(max(0.0, min(100.0, valor)), 2)
    if codigo == "Temperatura_CPU":
        return round(max(20.0, min(110.0, valor)), 2)
    if codigo == "Qtd_Processos":
        return float(max(1, round(valor)))
    return round(max(0.0, valor), 2)


def gerar_valor_componente(
    componente: dict,
    instante: datetime,
    feriados: dict[date, str],
    rng: random.Random,
    estado: dict,
    agenda: list[dict],
) -> float:
    codigo = componente["codigo"]
    if codigo in INCREMENTOS_CONTADORES:
        minimo, maximo = INCREMENTOS_CONTADORES[codigo]
        anterior = estado.setdefault(codigo, rng.uniform(1_000_000, 20_000_000))
        incremento = rng.uniform(minimo, maximo) * fator_movimento(instante, feriados)
        atual = anterior + max(0.0, incremento * rng.uniform(0.65, 1.35))
        estado[codigo] = atual
        return round(atual, 2)

    valor = valor_base(codigo, instante, feriados, rng, estado)
    valor = aplicar_episodios(valor, instante, agenda)
    return limitar_valor(codigo, valor)


def validar_limites(servidores: list[Servidor]) -> list[str]:
    avisos = []
    for servidor in servidores:
        for componente in servidor.componentes:
            codigo = componente["codigo"]
            atencao = componente["atencao"]
            critico = componente["critico"]
            if codigo not in COMPONENTES_CONHECIDOS:
                avisos.append(
                    f"{servidor.nome}: {codigo} não existe em COLETORES "
                    "no Script_Extracao.py."
                )
            if codigo in INCREMENTOS_CONTADORES and (
                atencao is not None or critico is not None
            ):
                avisos.append(
                    f"{servidor.nome}/{codigo}: contador acumulativo "
                    f"({componente['unidade']}); revisar limites "
                    f"{atencao}/{critico} antes do replay Java."
                )
            if (
                atencao is not None
                and critico is not None
                and critico <= atencao
            ):
                avisos.append(
                    f"{servidor.nome}/{codigo}: limite crítico precisa ser "
                    "maior que o limite de atenção."
                )
    return avisos


def gerar_arquivo_servidor_dia(
    servidor: Servidor,
    dia: date,
    pasta_saida: Path,
    feriados: dict[date, str],
    seed: int,
    estados: dict,
    agendas: dict[str, list[dict]],
    inicio_historico: datetime,
) -> tuple[int, list[Path]]:
    pasta = (
        pasta_saida
        / "bronze"
        / str(servidor.id_empresa)
        / str(servidor.id_aeroporto)
        / nome_seguro(servidor.token)
        / dia.strftime("%d-%m-%Y")
    )
    arquivos = []
    linhas_geradas = 0

    for hora in range(24):
        pasta_hora = pasta / f"{hora:02d}"
        for minuto in range(60):
            instante_minuto = datetime.combine(dia, time(hora, minuto))
            registros = []
            for segundo in range(0, 60, INTERVALO_SEGUNDOS):
                instante = instante_minuto + timedelta(seconds=segundo)
                registro = {
                    "TimeStamp": instante.strftime("%Y-%m-%d %H:%M:%S"),
                    "IdAeroporto": servidor.id_aeroporto,
                }
                for componente in servidor.componentes:
                    codigo = componente["codigo"]
                    if codigo not in COMPONENTES_CONHECIDOS:
                        continue

                    rng = random.Random(
                        hash_seed(
                            (
                                seed,
                                servidor.token,
                                codigo,
                                instante.strftime("%Y-%m-%d-%H-%M-%S"),
                            )
                        )
                    )
                    estado = estados.setdefault(
                        (servidor.token, codigo),
                        {"inicio": inicio_historico},
                    )
                    registro[codigo] = gerar_valor_componente(
                        componente,
                        instante,
                        feriados,
                        rng,
                        estado,
                        agendas.get(codigo, []),
                    )
                registros.append(registro)

            nome = (
                f"{servidor.token}-{dia.strftime('%Y-%m-%d')}-"
                f"{hora:02d}-{minuto:02d}-components.csv"
            )
            pasta_hora.mkdir(parents=True, exist_ok=True)
            caminho = pasta_hora / nome
            colunas = ["TimeStamp", "IdAeroporto"]
            for componente in servidor.componentes:
                codigo = componente["codigo"]
                if codigo in COMPONENTES_CONHECIDOS and codigo not in colunas:
                    colunas.append(codigo)

            with caminho.open("w", newline="", encoding="utf-8") as arquivo:
                escritor = csv.DictWriter(
                    arquivo,
                    fieldnames=colunas,
                    delimiter=";",
                    extrasaction="ignore",
                )
                escritor.writeheader()
                escritor.writerows(registros)

            arquivos.append(caminho)
            linhas_geradas += len(registros)
    return linhas_geradas, arquivos


def enviar_arquivos_s3(
    arquivos: list[Path],
    pasta_saida: Path,
    bucket: str,
) -> int:
    try:
        import boto3
    except ImportError as erro:
        raise RuntimeError(
            "Para --upload-s3 instale boto3: pip install boto3"
        ) from erro

    cliente = boto3.client("s3", region_name=REGIAO_PADRAO)
    enviados = 0
    for caminho in arquivos:
        relativo = caminho.relative_to(pasta_saida / "bronze")
        chave = "01-bronze/" + relativo.as_posix()
        cliente.upload_file(str(caminho), bucket, chave)
        enviados += 1
        if enviados % 1000 == 0:
            print(f"Uploads concluídos: {enviados}/{len(arquivos)}")
    return enviados


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gera histórico sintético MonTech no formato do coletor."
    )
    parser.add_argument("--days", type=int, default=60, help="Dias a gerar (máximo 60).")
    parser.add_argument(
        "--end-date",
        type=lambda valor: datetime.strptime(valor, "%Y-%m-%d").date(),
        default=date.today() - timedelta(days=1),
        help="Último dia do histórico, formato AAAA-MM-DD (padrão: ontem).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PASTA_PROJETO,
        help=(
            "Pasta-raiz da saída; os arquivos ficam em <output>/bronze. "
            "(padrão: raiz do projeto)."
        ),
    )
    parser.add_argument("--seed", type=int, default=20261130, help="Semente reproduzível.")
    parser.add_argument(
        "--upload-s3",
        action="store_true",
        help="Envia os arquivos para o bucket S3 indicado em --bucket.",
    )
    parser.add_argument("--bucket", default=os.getenv("MONTECH_BUCKET"))
    parser.add_argument(
        "--confirm-large-upload",
        action="store_true",
        help="Confirma explicitamente o upload de muitos objetos.",
    )
    args = parser.parse_args()

    if not 1 <= args.days <= MAX_DIAS:
        parser.error(f"--days deve estar entre 1 e {MAX_DIAS}.")
    if args.upload_s3 and not args.bucket:
        parser.error("Informe --bucket ou configure MONTECH_BUCKET.")
    if args.upload_s3 and not args.confirm_large_upload:
        parser.error(
            "O upload pode criar centenas de milhares de objetos. "
            "Revise a saída e use --confirm-large-upload para confirmar."
        )

    fim = args.end_date
    inicio_dia = fim - timedelta(days=args.days - 1)
    inicio = datetime.combine(inicio_dia, time(0, 0))
    fim_datetime = datetime.combine(fim, time(23, 59, 50))

    print("Consultando servidores e componentes ativos no MySQL...")
    servidores = carregar_servidores()
    avisos = validar_limites(servidores)
    feriados = calendario_feriados(inicio_dia, fim)

    print(f"Servidores ativos: {len(servidores)}")
    for servidor in servidores:
        print(
            f" - {servidor.nome} | token={servidor.token} | "
            f"empresa={servidor.id_empresa} ({servidor.empresa}) | "
            f"aeroporto={servidor.id_aeroporto} ({servidor.aeroporto}) | "
            f"componentes={len(servidor.componentes)}"
        )
    if avisos:
        print("ATENÇÃO — revisar limites/unidades antes do replay Java:")
        for aviso in avisos:
            print(" !", aviso)

    arquivos_previstos = len(servidores) * args.days * 24 * 60
    linhas_previstas = arquivos_previstos * REGISTROS_POR_MINUTO
    print(f"Período: {inicio_dia} até {fim} ({args.days} dias)")
    print(f"Arquivos components estimados: até {arquivos_previstos:,}")
    print(f"Registros estimados: até {linhas_previstas:,}")
    print(f"Saída local: {args.output.resolve() / 'bronze'}")
    resposta = input(
        "A geração criará muitos arquivos pequenos. Continuar? [s/N] "
    ).strip().lower()
    if resposta not in {"s", "sim"}:
        print("Geração cancelada.")
        return

    args.output.mkdir(parents=True, exist_ok=True)
    agendas_por_servidor = {}
    for servidor in servidores:
        agendas = {}
        for componente in servidor.componentes:
            codigo = componente["codigo"]
            agendas[codigo] = gerar_agenda_episodios(
                servidor,
                componente,
                inicio,
                fim_datetime,
                random.Random(hash_seed((args.seed, servidor.token, codigo))),
            )
        agendas_por_servidor[servidor.token] = agendas

    estados = {}
    todos_arquivos = []
    total_linhas = 0
    for servidor in servidores:
        print(f"Gerando {servidor.nome}...")
        for numero_dia in range(args.days):
            dia = inicio_dia + timedelta(days=numero_dia)
            linhas, arquivos = gerar_arquivo_servidor_dia(
                servidor,
                dia,
                args.output,
                feriados,
                args.seed,
                estados,
                agendas_por_servidor[servidor.token],
                inicio,
            )
            total_linhas += linhas
            todos_arquivos.extend(arquivos)
            print(
                f" {dia.isoformat()}: {len(arquivos)} arquivos, "
                f"{linhas:,} registros"
            )

    print("Geração concluída.")
    print(f"Arquivos: {len(todos_arquivos):,}")
    print(f"Registros: {total_linhas:,}")
    print(f"Pasta: {(args.output / 'bronze').resolve()}")

    if args.upload_s3:
        print(
            "ATENÇÃO: os CSVs serão enviados como objetos individuais ao S3; "
            "isso pode levar tempo e gerar custos."
        )
        confirmacao = input(
            f"Digite ENVIAR para subir {len(todos_arquivos):,} objetos "
            f"para s3://{args.bucket}/01-bronze/: "
        ).strip()
        if confirmacao != "ENVIAR":
            print("Upload cancelado. Os CSVs locais foram preservados.")
            return
        enviados = enviar_arquivos_s3(todos_arquivos, args.output, args.bucket)
        print(f"Upload finalizado: {enviados:,} objetos enviados.")


if __name__ == "__main__":
    main()
