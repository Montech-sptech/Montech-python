"""Simula alertas Java usando o histórico Gold e produz eventos JSON na Bronze.

O módulo não acessa serviços externos: recebe a referência local de limites,
aplica a sustentação por componente e grava os eventos de forma determinística.
"""

import hashlib
import json
import math
import os
import random
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd


PREFIXO_BRONZE = "01-bronze"
COLUNAS_REFERENCIA = (
    "token",
    "idServidor",
    "nomeServidor",
    "idAeroporto",
    "nomeAeroporto",
    "codigoAeroporto",
    "idEmpresa",
    "idServidorComponente",
    "nomeComponente",
    "nomeCodigo",
    "unidadeMedida",
    "limiteAtencao",
    "limiteCritico",
)
ALIAS_CAMPOS = {
    "Swap_In": "Swap_In_MB_s",
    "Swap_Out": "Swap_Out_MB_s",
    "Disco_Read_Bytes": "Disco_Read_MB_s",
    "Disco_Write_Bytes": "Disco_Write_MB_s",
    "Rede_Bytes_Enviados": "Rede_Bytes_Enviados_MB_s",
    "Rede_Bytes_Recebidos": "Rede_Bytes_Recebidos_MB_s",
}
CAMPOS_SAIDA = (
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
)


@dataclass(frozen=True)
class ConfiguracaoSimulacao:
    minutos_para_alertar: int = 5
    tolerancia_ms: int = 90_000
    fuso_horario: str = "America/Sao_Paulo"
    simular_fechamento: bool = False
    fechamento_min_h: int = 2
    fechamento_max_h: int = 5
    semente_fechamento: str = "0"
    base_link_jira: str = "https://jira-simulado.local"


@dataclass(frozen=True)
class ComponenteReferencia:
    token: str
    id_servidor: int
    nome_servidor: str
    id_aeroporto: int
    nome_aeroporto: str
    codigo_aeroporto: str
    id_empresa: int
    id_servidor_componente: int
    nome_componente: str
    nome_codigo: str
    unidade_medida: Optional[str]
    limite_atencao: Optional[float]
    limite_critico: Optional[float]


@dataclass
class EstadoSustentacao:
    minutos_atencao: int = 0
    minutos_critico: int = 0
    ultimo_ate: Optional[int] = None
    ultimo_valor: Optional[float] = None


@dataclass
class ChamadoSimulado:
    componente: ComponenteReferencia
    dt_inicio: int
    severidade: str
    valor_medido: float
    titulo: str
    descricao: str
    dt_fechamento_programado: Optional[int]
    evoluiu_critico: bool = False
    dt_fim: Optional[int] = None

    @property
    def tipo_chamado(self) -> str:
        if self.evoluiu_critico:
            return "PROGRESSIVO"
        return self.severidade


def configuracao_do_ambiente(
    ambiente: Optional[dict] = None,
) -> ConfiguracaoSimulacao:
    env = os.environ if ambiente is None else ambiente

    def inteiro(nome: str, padrao: int) -> int:
        valor = env.get(nome, str(padrao)).strip()
        try:
            return int(valor)
        except ValueError as erro:
            raise ValueError(f"{nome} deve ser um inteiro.") from erro

    fechamento_raw = env.get("SIMULAR_FECHAMENTO", "false").strip().lower()
    if fechamento_raw not in ("true", "false"):
        raise ValueError("SIMULAR_FECHAMENTO deve ser true ou false.")

    config = ConfiguracaoSimulacao(
        minutos_para_alertar=inteiro("MINUTOS_PARA_ALERTAR", 5),
        tolerancia_ms=inteiro("TOLERANCIA_REGISTROS_MS", 90_000),
        fuso_horario=env.get(
            "FUSO_HORARIO",
            "America/Sao_Paulo",
        ).strip(),
        simular_fechamento=fechamento_raw == "true",
        fechamento_min_h=inteiro("FECHAMENTO_MIN_H", 2),
        fechamento_max_h=inteiro("FECHAMENTO_MAX_H", 5),
        semente_fechamento=env.get("SEMENTE_FECHAMENTO", "0"),
        base_link_jira=env.get(
            "BASE_LINK_JIRA",
            "https://jira-simulado.local",
        ).rstrip("/"),
    )
    if config.minutos_para_alertar < 1:
        raise ValueError("MINUTOS_PARA_ALERTAR deve ser maior que zero.")
    if config.tolerancia_ms < 0:
        raise ValueError("TOLERANCIA_REGISTROS_MS não pode ser negativo.")
    if config.fechamento_min_h < 0:
        raise ValueError("FECHAMENTO_MIN_H não pode ser negativo.")
    if config.fechamento_max_h < config.fechamento_min_h:
        raise ValueError(
            "FECHAMENTO_MAX_H deve ser maior ou igual a FECHAMENTO_MIN_H."
        )
    try:
        ZoneInfo(config.fuso_horario)
    except Exception as erro:
        raise ValueError(
            f"FUSO_HORARIO inválido: {config.fuso_horario}"
        ) from erro
    if not config.base_link_jira:
        raise ValueError("BASE_LINK_JIRA não pode ser vazio.")
    return config


def _texto_opcional(valor) -> Optional[str]:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto if texto else None


def _inteiro_referencia(valor, coluna: str) -> int:
    texto = _texto_opcional(valor)
    if texto is None:
        raise ValueError(f"Campo obrigatório vazio no CSV de referência: {coluna}")
    try:
        numero = float(texto.replace(",", "."))
    except ValueError as erro:
        raise ValueError(
            f"Valor inválido em {coluna} no CSV de referência: {texto}"
        ) from erro
    if not math.isfinite(numero) or not numero.is_integer():
        raise ValueError(
            f"Valor em {coluna} deve ser um inteiro: {texto}"
        )
    return int(numero)


def _numero_opcional(valor, coluna: str) -> Optional[float]:
    texto = _texto_opcional(valor)
    if texto is None or texto.lower() in ("null", "none", "nan"):
        return None
    try:
        numero = float(texto.replace(",", "."))
    except ValueError as erro:
        raise ValueError(f"Número inválido em {coluna}: {texto}") from erro
    if not math.isfinite(numero):
        raise ValueError(f"Número não finito em {coluna}: {texto}")
    return numero


def carregar_referencias(caminho_csv: Path) -> List[ComponenteReferencia]:
    try:
        tabela = pd.read_csv(
            caminho_csv,
            sep=None,
            engine="python",
            dtype=str,
            keep_default_na=False,
        )
    except (OSError, pd.errors.ParserError) as erro:
        raise ValueError(
            f"Não foi possível ler o CSV de referência {caminho_csv}: {erro}"
        ) from erro

    ausentes = sorted(set(COLUNAS_REFERENCIA) - set(tabela.columns))
    if ausentes:
        raise ValueError(
            "Colunas ausentes no CSV de referência: "
            + ", ".join(ausentes)
        )

    referencias = []
    identificadores = set()
    for numero_linha, linha in tabela.iterrows():
        token = _texto_opcional(linha["token"])
        nome_codigo = _texto_opcional(linha["nomeCodigo"])
        if token is None or nome_codigo is None:
            raise ValueError(
                f"token e nomeCodigo são obrigatórios na linha {numero_linha + 2}."
            )

        chave = (
            token,
            _inteiro_referencia(
                linha["idServidorComponente"],
                "idServidorComponente",
            ),
        )
        if chave in identificadores:
            raise ValueError(
                "Componente duplicado no CSV de referência: "
                f"token={chave[0]}, idServidorComponente={chave[1]}"
            )
        identificadores.add(chave)

        nome_servidor = _texto_opcional(linha["nomeServidor"])
        nome_aeroporto = _texto_opcional(linha["nomeAeroporto"])
        nome_componente = _texto_opcional(linha["nomeComponente"])
        codigo_aeroporto = _texto_opcional(linha["codigoAeroporto"])
        if not all((
            nome_servidor,
            nome_aeroporto,
            nome_componente,
            codigo_aeroporto,
        )):
            raise ValueError(
                f"Nomes e codigoAeroporto são obrigatórios na linha {numero_linha + 2}."
            )

        referencias.append(ComponenteReferencia(
            token=token,
            id_servidor=_inteiro_referencia(linha["idServidor"], "idServidor"),
            nome_servidor=nome_servidor,
            id_aeroporto=_inteiro_referencia(
                linha["idAeroporto"],
                "idAeroporto",
            ),
            nome_aeroporto=nome_aeroporto,
            codigo_aeroporto=codigo_aeroporto,
            id_empresa=_inteiro_referencia(linha["idEmpresa"], "idEmpresa"),
            id_servidor_componente=chave[1],
            nome_componente=nome_componente,
            nome_codigo=nome_codigo,
            unidade_medida=_texto_opcional(linha["unidadeMedida"]),
            limite_atencao=_numero_opcional(
                linha["limiteAtencao"],
                "limiteAtencao",
            ),
            limite_critico=_numero_opcional(
                linha["limiteCritico"],
                "limiteCritico",
            ),
        ))

    referencias.sort(
        key=lambda item: (item.token, item.id_servidor_componente)
    )
    return referencias


def _inteiro_epoch(valor, caminho: Path) -> int:
    if isinstance(valor, bool):
        raise ValueError(f"ate inválido no histórico {caminho}")
    try:
        numero = int(valor)
    except (TypeError, ValueError) as erro:
        raise ValueError(f"ate inválido no histórico {caminho}") from erro
    if str(valor).strip() not in (str(numero), f"{numero}.0"):
        raise ValueError(f"ate deve ser inteiro em milissegundos: {caminho}")
    return numero


def carregar_historicos(
    pasta_historico: Path,
    tokens_ativos: set,
) -> Dict[str, List[dict]]:
    """Carrega snapshots por token e ordena cada sequência pelo epoch `ate`."""
    if not pasta_historico.is_dir():
        raise FileNotFoundError(
            f"Pasta do histórico Java não encontrada: {pasta_historico}"
        )

    historicos = {token: [] for token in tokens_ativos}
    for pasta_token in sorted(pasta_historico.iterdir()):
        if not pasta_token.is_dir():
            continue
        token = pasta_token.name
        if token not in tokens_ativos:
            print(
                f"[AVISO] Token {token} não existe no CSV de referência ativo; "
                "histórico ignorado."
            )
            continue

        for caminho in sorted(pasta_token.rglob("*.json")):
            try:
                with caminho.open("r", encoding="utf-8") as arquivo:
                    registro = json.load(arquivo)
            except (OSError, json.JSONDecodeError) as erro:
                raise ValueError(
                    f"Não foi possível ler o histórico {caminho}: {erro}"
                ) from erro
            if not isinstance(registro, dict):
                raise ValueError(f"Registro histórico deve ser objeto: {caminho}")
            if registro.get("token") != token:
                raise ValueError(
                    f"Token do JSON não corresponde à pasta: {caminho}"
                )
            if not isinstance(registro.get("valores"), dict):
                raise ValueError(f"valores deve ser objeto: {caminho}")
            imputados = registro.get("imputados")
            if not isinstance(imputados, list) or not all(
                isinstance(campo, str) for campo in imputados
            ):
                raise ValueError(f"imputados deve ser lista de textos: {caminho}")

            historicos[token].append({
                "ate": _inteiro_epoch(registro.get("ate"), caminho),
                "valores": registro["valores"],
                "imputados": set(imputados),
                "caminho": caminho,
            })

    for registros in historicos.values():
        registros.sort(key=lambda item: item["ate"])
    return historicos


def _numero_medicao(valor, token: str, campo: str, ate: int) -> Optional[float]:
    if valor is None:
        return None
    if isinstance(valor, bool):
        raise ValueError(
            f"Valor booleano em {campo} para {token} no timestamp {ate}."
        )
    try:
        numero = float(valor)
    except (TypeError, ValueError) as erro:
        raise ValueError(
            f"Valor inválido em {campo} para {token} no timestamp {ate}."
        ) from erro
    if not math.isfinite(numero):
        raise ValueError(
            f"Valor não finito em {campo} para {token} no timestamp {ate}."
        )
    return numero


def _texto_double_java(valor: Optional[float]) -> str:
    return "null" if valor is None else str(float(valor))


def _texto_descricao(
    componente: ComponenteReferencia,
    valor: float,
) -> str:
    unidade = componente.unidade_medida or ""
    texto = (
        f"{componente.nome_componente}: {valor:.2f} {unidade} "
        f"(atenção >= {_texto_double_java(componente.limite_atencao)} | "
        f"crítico >= {_texto_double_java(componente.limite_critico)}) "
        f"- servidor {componente.nome_servidor}"
    )
    return texto[:255]


def _novo_chamado(
    componente: ComponenteReferencia,
    severidade: str,
    valor: float,
    ate: int,
    config: ConfiguracaoSimulacao,
) -> ChamadoSimulado:
    dt_inicio = (ate // 1000) * 1000
    fechado_em = None
    if config.simular_fechamento:
        material_semente = (
            f"{config.semente_fechamento}:"
            f"{componente.id_servidor_componente}:{dt_inicio}"
        ).encode("utf-8")
        seed = int.from_bytes(
            hashlib.sha256(material_semente).digest()[:8],
            "big",
        )
        duracao_horas = random.Random(seed).randint(
            config.fechamento_min_h,
            config.fechamento_max_h,
        )
        fechado_em = dt_inicio + duracao_horas * 60 * 60 * 1000

    prefixo_titulo = (
        "Alerta crítico" if severidade == "CRITICO" else "Atenção"
    )
    titulo = (
        f"{prefixo_titulo} - {componente.nome_componente} no servidor "
        f"{componente.nome_servidor} do aeroporto: "
        f"{componente.nome_aeroporto}"
    )[:200]
    return ChamadoSimulado(
        componente=componente,
        dt_inicio=dt_inicio,
        severidade=severidade,
        valor_medido=valor,
        titulo=titulo,
        descricao=_texto_descricao(componente, valor),
        dt_fechamento_programado=fechado_em,
    )


def _avaliar_registro(
    componente: ComponenteReferencia,
    registro: dict,
    estado: EstadoSustentacao,
    campo: str,
    config: ConfiguracaoSimulacao,
) -> Tuple[bool, Optional[str], Optional[float]]:
    ate = registro["ate"]
    if estado.ultimo_ate is not None:
        if ate <= estado.ultimo_ate:
            return False, None, None
        if ate - estado.ultimo_ate > config.tolerancia_ms:
            estado.minutos_atencao = 0
            estado.minutos_critico = 0

    estado.ultimo_ate = ate
    valor_original = registro["valores"].get(campo)
    if valor_original is None or campo in registro["imputados"]:
        return True, None, None

    valor = _numero_medicao(valor_original, componente.token, campo, ate)
    if valor is None:
        return True, None, None

    estado.ultimo_valor = valor
    critico = (
        componente.limite_critico is not None
        and valor >= componente.limite_critico
    )
    atencao = critico or (
        componente.limite_atencao is not None
        and valor >= componente.limite_atencao
    )
    estado.minutos_critico = (
        estado.minutos_critico + 1 if critico else 0
    )
    estado.minutos_atencao = (
        estado.minutos_atencao + 1 if atencao else 0
    )

    if estado.minutos_critico >= config.minutos_para_alertar:
        return True, "CRITICO", valor
    if estado.minutos_atencao >= config.minutos_para_alertar:
        return True, "ATENCAO", valor
    return True, "NORMAL", valor


def _simular_componente(
    componente: ComponenteReferencia,
    registros: List[dict],
    config: ConfiguracaoSimulacao,
) -> List[ChamadoSimulado]:
    campo = ALIAS_CAMPOS.get(componente.nome_codigo, componente.nome_codigo)
    possui_campo = any(campo in registro["valores"] for registro in registros)
    if not possui_campo:
        print(
            f"[AVISO] {componente.token}/{componente.nome_componente}: "
            f"campo {campo} ausente em todo o histórico; componente ignorado."
        )
        return []

    estado = EstadoSustentacao()
    chamados = []
    chamado_aberto = None
    avisou_campo_ausente = False

    for registro in registros:
        if campo not in registro["valores"] and not avisou_campo_ausente:
            print(
                f"[AVISO] {componente.token}/{componente.nome_componente}: "
                f"campo {campo} ausente em alguns registros; tratados como "
                "sem medição."
            )
            avisou_campo_ausente = True

        processado, severidade, valor = _avaliar_registro(
            componente,
            registro,
            estado,
            campo,
            config,
        )
        if not processado:
            continue

        ate = registro["ate"]
        fechou_neste_registro = False
        if (
            chamado_aberto is not None
            and config.simular_fechamento
            and chamado_aberto.dt_fechamento_programado is not None
            and ate >= chamado_aberto.dt_fechamento_programado
        ):
            chamado_aberto.dt_fim = (
                chamado_aberto.dt_fechamento_programado
            )
            chamados.append(chamado_aberto)
            chamado_aberto = None
            fechou_neste_registro = True

        if severidade in (None, "NORMAL") or valor is None:
            continue

        if chamado_aberto is not None:
            if (
                chamado_aberto.severidade == "ATENCAO"
                and severidade == "CRITICO"
            ):
                chamado_aberto.severidade = "CRITICO"
                chamado_aberto.evoluiu_critico = True
                chamado_aberto.valor_medido = valor
                chamado_aberto.titulo = (
                    f"Alerta crítico - {componente.nome_componente} no "
                    f"servidor {componente.nome_servidor} do aeroporto: "
                    f"{componente.nome_aeroporto}"
                )[:200]
                chamado_aberto.descricao = _texto_descricao(
                    componente,
                    valor,
                )
            continue

        if not fechou_neste_registro:
            chamado_aberto = _novo_chamado(
                componente,
                severidade,
                valor,
                ate,
                config,
            )

    if chamado_aberto is not None:
        chamados.append(chamado_aberto)
    return chamados


def _evento_chamado(
    chamado: ChamadoSimulado,
    id_chamado: int,
    chave_jira: str,
    evento: str,
    config: ConfiguracaoSimulacao,
) -> dict:
    componente = chamado.componente
    fechado = evento == "FECHADO"
    dt_evento = chamado.dt_fim if fechado else chamado.dt_inicio
    return {
        "versao": 1,
        "evento": evento,
        "chaveJira": chave_jira,
        "linkJira": f"{config.base_link_jira}/browse/{chave_jira}",
        "idChamado": id_chamado,
        "statusChamado": "FECHADO" if fechado else "ABERTO",
        "tipoChamado": chamado.tipo_chamado,
        "titulo": chamado.titulo,
        "descricao": chamado.descricao,
        "idEmpresa": componente.id_empresa,
        "idAeroporto": componente.id_aeroporto,
        "codigoAeroporto": componente.codigo_aeroporto,
        "nomeAeroporto": componente.nome_aeroporto,
        "idServidor": componente.id_servidor,
        "token": componente.token,
        "nomeServidor": componente.nome_servidor,
        "idServidorComponente": componente.id_servidor_componente,
        "nomeCodigo": componente.nome_codigo,
        "nomeComponente": componente.nome_componente,
        "unidadeMedida": componente.unidade_medida,
        "valorMedido": chamado.valor_medido,
        "limiteAtencao": componente.limite_atencao,
        "limiteCritico": componente.limite_critico,
        "dtInicio": chamado.dt_inicio,
        "dtFim": chamado.dt_fim if fechado else None,
        "dtEvento": dt_evento,
    }


def _data_local(epoch_ms: int, fuso_horario: str) -> str:
    instante_utc = datetime.fromtimestamp(
        epoch_ms // 1000,
        tz=timezone.utc,
    )
    return instante_utc.astimezone(ZoneInfo(fuso_horario)).strftime("%d-%m-%Y")


def _validar_componente_de_caminho(valor: str, nome: str) -> str:
    texto = str(valor)
    if not texto or texto in (".", "..") or "/" in texto or "\\" in texto:
        raise ValueError(f"{nome} inválido para caminho local: {texto!r}")
    return texto


def _gravar_json_compacto(caminho: Path, conteudo: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho_temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=caminho.parent,
            prefix=f".{caminho.name}.",
            suffix=".tmp",
            delete=False,
        ) as arquivo:
            caminho_temporario = Path(arquivo.name)
            json.dump(
                conteudo,
                arquivo,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(caminho_temporario, caminho)
        caminho_temporario = None
    finally:
        if caminho_temporario is not None and caminho_temporario.exists():
            caminho_temporario.unlink()


def simular_java_local(
    pasta_historico: Path,
    caminho_referencia: Path,
    raiz_bronze: Path,
    config: ConfiguracaoSimulacao,
) -> List[Path]:
    """Simula os chamados e regrava somente a saída de chamados na Bronze."""
    referencias = carregar_referencias(caminho_referencia)
    tokens_ativos = {referencia.token for referencia in referencias}
    historicos = carregar_historicos(pasta_historico, tokens_ativos)

    if config.simular_fechamento:
        print(
            "[AVISO] SIMULAR_FECHAMENTO=true: fechamentos são simulados "
            "deterministicamente; não há Jira envolvido."
        )
    else:
        print(
            "[AVISO] SIMULAR_FECHAMENTO=false: chamados não são fechados; "
            "cada componente pode gerar no máximo um chamado."
        )

    # Cada componente é avaliado independentemente; a numeração só ocorre
    # depois para manter chaves estáveis entre execuções idênticas.
    chamados = []
    for referencia in referencias:
        chamados.extend(
            _simular_componente(
                referencia,
                historicos[referencia.token],
                config,
            )
        )

    chamados.sort(
        key=lambda chamado: (
            chamado.dt_inicio,
            chamado.componente.id_servidor_componente,
            chamado.componente.token,
        )
    )

    eventos_saida = []
    for numero, chamado in enumerate(chamados, start=1):
        chave_jira = f"LOGS-{numero}"
        eventos = [
            _evento_chamado(
                chamado,
                numero,
                chave_jira,
                "ABERTO",
                config,
            )
        ]
        if chamado.dt_fim is not None:
            eventos.append(
                _evento_chamado(
                    chamado,
                    numero,
                    chave_jira,
                    "FECHADO",
                    config,
                )
            )
        for evento in eventos:
            pasta_servidor = (
                _validar_componente_de_caminho(
                    str(chamado.componente.id_empresa),
                    "idEmpresa",
                ),
                _validar_componente_de_caminho(
                    str(chamado.componente.id_aeroporto),
                    "idAeroporto",
                ),
                _validar_componente_de_caminho(
                    chamado.componente.token,
                    "token",
                ),
            )
            pasta_data = _data_local(
                evento["dtEvento"],
                config.fuso_horario,
            )
            nome_arquivo = f"{chave_jira}-{evento['evento']}.json"
            caminho = (
                raiz_bronze
                / PREFIXO_BRONZE
                / pasta_servidor[0]
                / pasta_servidor[1]
                / "chamados"
                / pasta_servidor[2]
                / pasta_data
                / nome_arquivo
            )
            eventos_saida.append((caminho, evento))

    pastas_saida = {
        raiz_bronze
        / PREFIXO_BRONZE
        / _validar_componente_de_caminho(
            str(referencia.id_empresa),
            "idEmpresa",
        )
        / _validar_componente_de_caminho(
            str(referencia.id_aeroporto),
            "idAeroporto",
        )
        / "chamados"
        / _validar_componente_de_caminho(referencia.token, "token")
        for referencia in referencias
    }
    for pasta in sorted(pastas_saida):
        if pasta.is_symlink():
            raise ValueError(f"Não é permitido limpar link simbólico: {pasta}")
        if pasta.exists():
            shutil.rmtree(pasta)

    arquivos_gerados = []
    for caminho, evento in sorted(
        eventos_saida,
        key=lambda item: str(item[0]),
    ):
        if tuple(evento) != CAMPOS_SAIDA:
            raise ValueError("Ordem ou conjunto de campos de saída inválido.")
        _gravar_json_compacto(caminho, evento)
        arquivos_gerados.append(caminho)

    contagem_por_componente = {
        (
            referencia.token,
            referencia.id_servidor_componente,
        ): 0
        for referencia in referencias
    }
    for chamado in chamados:
        chave = (
            chamado.componente.token,
            chamado.componente.id_servidor_componente,
        )
        contagem_por_componente[chave] += 1

    print(f"[JAVA SIMULADO] Chamados: {len(chamados)}")
    for referencia in referencias:
        total = contagem_por_componente[
            (referencia.token, referencia.id_servidor_componente)
        ]
        print(
            f"  {referencia.token}/{referencia.nome_componente} "
            f"(idServidorComponente={referencia.id_servidor_componente}): "
            f"{total}"
        )

    if arquivos_gerados:
        print("[JAVA SIMULADO] Exemplos de arquivos gerados:")
        for caminho in sorted(arquivos_gerados, key=str)[:2]:
            print(f"  {caminho}")
            print(f"  {caminho.read_text(encoding='utf-8')}")
    else:
        print("[JAVA SIMULADO] Nenhum arquivo de chamado gerado.")

    return arquivos_gerados
