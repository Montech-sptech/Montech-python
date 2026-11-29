import argparse
import csv
import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path


CAMPOS_CSV = [
    "data_referencia",
    "idEmpresa",
    "idAeroporto",
    "categoria",
    "servico_origem",
    "custo_usd",
    "quantidade_uso",
    "unidade_uso",
]


CATEGORIAS = [
    {
        "categoria": "servidor_aplicacao",
        "servico_origem": "EC2",
        "percentual": 0.357,
        "unidade_uso": "horas",
    },
    {
        "categoria": "banco_dados",
        "servico_origem": "RDS-Rateado",
        "percentual": 0.189,
        "unidade_uso": "horas",
    },
    {
        "categoria": "tratamento_processamento_dados",
        "servico_origem": "Lambda-SilverToGold",
        "percentual": 0.166,
        "unidade_uso": "invocacoes",
    },
    {
        "categoria": "captura_ingestao",
        "servico_origem": "Lambda-Captura",
        "percentual": 0.138,
        "unidade_uso": "invocacoes",
    },
    {
        "categoria": "armazenamento_datalake",
        "servico_origem": "S3",
        "percentual": 0.070,
        "unidade_uso": "gb",
    },
    {
        "categoria": "observabilidade_rede",
        "servico_origem": "CloudWatch-Transfer",
        "percentual": 0.080,
        "unidade_uso": "gb",
    },
]


def descobrir_ultimo_dia(csv_path: Path):
    if not csv_path.exists():
        return None

    ultimo = None
    with csv_path.open("r", newline="", encoding="utf-8") as f:
        leitor = csv.DictReader(f, delimiter=";")
        for linha in leitor:
            data_txt = (linha.get("data_referencia") or "").strip()
            if not data_txt:
                continue
            try:
                data_linha = datetime.strptime(data_txt, "%Y-%m-%d").date()
            except ValueError:
                continue
            if ultimo is None or data_linha > ultimo:
                ultimo = data_linha
    return ultimo


def nome_arquivo(id_empresa: int, referencia: date) -> str:
    return f"{id_empresa}_{referencia.strftime('%Y-%m')}.csv"


def garantir_arquivo(csv_path: Path):
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    if csv_path.exists():
        return
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV, delimiter=";")
        writer.writeheader()


def fator_semana(dia: date) -> float:
    if dia.weekday() in (4, 6):
        return 1.08
    if dia.weekday() == 5:
        return 0.93
    return 1.0


def gerar_total_diario(base_diaria_usd: float, dia: date) -> float:
    ruido = random.uniform(-0.04, 0.05)
    total = base_diaria_usd * fator_semana(dia) * (1 + ruido)
    return round(max(total, base_diaria_usd * 0.75), 2)


def gerar_quantidade_uso(categoria: str, custo_categoria: float) -> float:
    if categoria == "servidor_aplicacao":
        return round(custo_categoria / 2.1, 2)
    if categoria == "banco_dados":
        return round(custo_categoria / 2.6, 2)
    if categoria in ("tratamento_processamento_dados", "captura_ingestao"):
        return round(custo_categoria * random.uniform(750, 1100), 2)
    if categoria == "armazenamento_datalake":
        return round(custo_categoria / random.uniform(8.5, 12.0), 3)
    return round(custo_categoria / random.uniform(4.0, 7.5), 3)


def gerar_registros_do_dia(id_empresa: int, id_aeroporto: int, dia: date, base_diaria_usd: float):
    total_diario = gerar_total_diario(base_diaria_usd, dia)
    registros = []

    acumulado = 0.0
    for idx, cfg in enumerate(CATEGORIAS):
        if idx < len(CATEGORIAS) - 1:
            custo = round(total_diario * cfg["percentual"], 2)
            acumulado += custo
        else:
            custo = round(total_diario - acumulado, 2)

        uso = gerar_quantidade_uso(cfg["categoria"], custo)

        registros.append(
            {
                "data_referencia": dia.strftime("%Y-%m-%d"),
                "idEmpresa": id_empresa,
                "idAeroporto": id_aeroporto,
                "categoria": cfg["categoria"],
                "servico_origem": cfg["servico_origem"],
                "custo_usd": f"{custo:.2f}",
                "quantidade_uso": f"{uso:.3f}" if cfg["unidade_uso"] == "gb" else f"{uso:.2f}",
                "unidade_uso": cfg["unidade_uso"],
            }
        )

    return registros, total_diario


def append_registros(csv_path: Path, registros):
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV, delimiter=";")
        writer.writerows(registros)


def main():
    parser = argparse.ArgumentParser(
        description="Gera registros financeiros simulados em loop na pasta financeiroCSVS."
    )
    parser.add_argument("--idEmpresa", type=int, default=1)
    parser.add_argument("--idAeroporto", type=int, default=1)
    parser.add_argument("--baseDiariaUsd", type=float, default=1497.75)
    parser.add_argument("--intervaloSegundos", type=float, default=3.0)
    parser.add_argument(
        "--dataInicial",
        type=str,
        default=None,
        help="Formato YYYY-MM-DD. Se omitida, continua após o último dia do CSV ou usa hoje.",
    )
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    out_dir = base_dir / "financeiroCSVS"

    if args.dataInicial:
        dia_atual = datetime.strptime(args.dataInicial, "%Y-%m-%d").date()
    else:
        arquivo_mes_atual = out_dir / nome_arquivo(args.idEmpresa, date.today())
        ultimo_dia = descobrir_ultimo_dia(arquivo_mes_atual)
        dia_atual = (ultimo_dia + timedelta(days=1)) if ultimo_dia else date.today()

    print("Iniciando simulacao financeira em loop.")
    print("Para encerrar, pressione Ctrl+C.")

    try:
        while True:
            arquivo = out_dir / nome_arquivo(args.idEmpresa, dia_atual)
            garantir_arquivo(arquivo)

            registros, total_dia = gerar_registros_do_dia(
                id_empresa=args.idEmpresa,
                id_aeroporto=args.idAeroporto,
                dia=dia_atual,
                base_diaria_usd=args.baseDiariaUsd,
            )
            append_registros(arquivo, registros)

            print(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"dia={dia_atual} total={total_dia:.2f} "
                f"linhas={len(registros)} arquivo={arquivo.name}"
            )

            dia_atual = dia_atual + timedelta(days=1)
            time.sleep(max(args.intervaloSegundos, 0.1))
    except KeyboardInterrupt:
        print("\nSimulacao encerrada pelo usuario.")


if __name__ == "__main__":
    main()
