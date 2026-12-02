# MonTech · Especificação de geração de dados (Datalake Medalhão)

Objetivo: gerar dados simulados para alimentar o Dashboard Financeiro, passando por Bronze (CSV), Silver (CSV) e Gold (JSON).

## 1. Parâmetros gerais

| Parâmetro | Valor |
|---|---|
| Período | 01/08/2026 até a data atual (na última janela de 6h) |
| Frequência | 1 registro a cada 6h (00:00, 06:00, 12:00, 18:00 UTC), 4 por dia |
| Moeda dos custos AWS | USD |
| Câmbio (parâmetro) | USD_BRL via AwesomeAPI para conversão no Gold |
| Semente aleatória | Fixa (ex.: 42), para reprodutibilidade |
| Escopo do Bronze | Apenas custos AWS por aeroporto |

## 2. Custos AWS (base: estimativa da calculadora)

A infraestrutura é compartilhada entre os aeroportos. Os valores abaixo representam o custo mensal total da plataforma.

| Serviço (campo `service`) | Descrição na estimativa | Custo mensal (USD) | Comportamento |
|---|---|---|---|
| S3 | datalake | 2,35 | 70% fixo + 30% variável por carga operacional |
| EC2 | Homologação e Produção (2x t3.small) | 30,37 | 100% fixo (carga consistente) |
| Lambda-Captura | Captura | 16,46 | 70% fixo + 30% variável por carga operacional |
| Lambda-BronzeToSilver | BronzeToSilver | 16,46 | 70% fixo + 30% variável por carga operacional |
| Lambda-SilverToGold | SilverToGold | 16,46 | 70% fixo + 30% variável por carga operacional |
| **Total** | | **82,10** | |

Regras:

- Custo base por registro = custo mensal ÷ (dias do mês × 4).
- Fator variável operacional é calculado por horário (00h/06h/12h/18h), sazonalidade semanal e tendência mensal.
- Custo do registro = base × (0,7 + 0,3 × fator variável) para S3 e Lambdas. EC2 = base.
- Ruído aleatório de ±2% (EC2: ±1%).
- O total mensal deve ficar dentro de ±3% da estimativa (US$ 82,10).
- O custo inicial de US$ 15,73 do S3 é pontual e **não entra** na série.
- Uso (`usage_value`): EC2 = 12 instância-horas por registro; cada Lambda = 1.080 invocações por registro; S3 = GB-mês proporcional (3 GB, crescendo ~1%/semana).

## 3. Bronze (CSV, dado bruto, 1 registro a cada 6h)

Arquivos mensais por aeroporto em `01-bronze/<idEmpresa>/<idAeroporto>/awsCusto_YYYY-MM.csv`.

| Coluna | Tipo | Exemplo |
|---|---|---|
| timestamp_utc | ISO 8601 | 2026-09-01T06:00:00Z |
| idEmpresa | inteiro | 1 |
| idAeroporto | inteiro | 2 |
| codigoAeroporto | string | CGH |
| service | string | EC2 |
| region | string | us-east-1 |
| aws_cost_usd | decimal (4 casas) | 0,2531 |
| usage_value | decimal (4 casas) | 12,0000 |
| usage_unit | string | instance-hours |

Imperfeições opcionais (recomendado, para a Silver ter o que tratar): ~0,5% de linhas duplicadas, ~0,5% de valores nulos e 1 ou 2 registros ausentes no período.
