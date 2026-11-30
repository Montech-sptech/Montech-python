# MonTech · Especificação de geração de dados (Datalake Medalhão)

Objetivo: gerar dados simulados para alimentar o Dashboard Financeiro, passando por Bronze (CSV), Silver (CSV) e Gold (JSON).

## 1. Parâmetros gerais

| Parâmetro | Valor |
|---|---|
| Período | 01/08/2026 a 20/11/2026 (112 dias: ago, set e out completos, nov até o dia 20). Agosto serve de mês anterior para setembro |
| Frequência | 1 registro a cada 6h (00:00, 06:00, 12:00, 18:00 UTC), 4 por dia |
| Moeda dos custos AWS | USD |
| Equipe | R$ 10.000,00 por mês, fixo |
| Câmbio (parâmetro) | USD_BRL = 5,40 (equipe = US$ 1.851,85/mês). Ajustar se necessário |
| Margem | 15% sobre (AWS + equipe), cobre funcionários e lucro |
| Clientes | 4 (Alpha, Beta, Gamma, Delta) |
| Semente aleatória | Fixa (ex.: 42), para reprodutibilidade |
| Onde entram equipe e 15% | **Somente na ETL (Gold).** O gerarFinanceiro (Bronze) não conhece esses valores |

## 2. Custos AWS (base: estimativa da calculadora)

A infraestrutura é compartilhada entre os clientes. Os valores abaixo são o custo da plataforma inteira.

| Serviço (campo `service`) | Descrição na estimativa | Custo mensal (USD) | Comportamento |
|---|---|---|---|
| S3 | datalake | 2,35 | 70% fixo + 30% variável com voos |
| EC2 | Homologação e Produção (2x t3.small) | 30,37 | 100% fixo (carga consistente) |
| Lambda-Captura | Captura | 16,46 | 70% fixo + 30% variável com voos |
| Lambda-BronzeToSilver | BronzeToSilver | 16,46 | 70% fixo + 30% variável com voos |
| Lambda-SilverToGold | SilverToGold | 16,46 | 70% fixo + 30% variável com voos |
| **Total** | | **82,10** | |

Regras:

- Custo base por registro = custo mensal ÷ (dias do mês × 4).
- Fator variável = voos totais do registro ÷ média de voos por registro no mês.
- Custo do registro = base × (0,7 + 0,3 × fator variável) para S3 e Lambdas. EC2 = base.
- Ruído aleatório de ±2% (EC2: ±1%).
- O total mensal deve ficar dentro de ±3% da estimativa (US$ 82,10).
- O custo inicial de US$ 15,73 do S3 é pontual e **não entra** na série.
- Uso (`usage_value`): EC2 = 12 instância-horas por registro (2 instâncias x 6h); cada Lambda = 1.080 invocações por registro (3 por minuto x 360 min); S3 = GB-mês proporcional (3 GB, crescendo ~1%/semana).

## 3. Voos por cliente

| Cliente (`client_id`) | Voos/dia (média) | Observação |
|---|---|---|
| alpha | ~340 | Cliente principal, calibrado pelo relatório de outubro (10.413 voos/mês) |
| beta | ~180 | |
| gamma | ~120 | |
| delta | ~60 | |
| **Total** | **~700** | Alpha fica em ~49%, projeto não depende de um só cliente |

Regras:

- Fator de fim de semana: sáb e dom = 0,88 do volume.
- Distribuição do dia pelos 4 registros: 00h = 10%, 06h = 35%, 12h = 35%, 18h = 20%.
- Ruído de ±5% por registro, valores inteiros.
- Tendência mensal: agosto = base; setembro = +1,5% sobre agosto; outubro = +4,7% sobre setembro; novembro = +0,6% sobre outubro.

## 4. Bronze (CSV, dado bruto, 1 registro a cada 6h)

**`bronze/aws_custos.csv`** (~2.240 linhas = 5 serviços x 448 registros)

| Coluna | Tipo | Exemplo |
|---|---|---|
| record_id | string (uuid) | 7f3a... |
| timestamp_utc | ISO 8601 | 2026-09-01T06:00:00Z |
| service | string | EC2 |
| region | string | us-east-1 |
| aws_cost_usd | decimal (4 casas) | 0,2531 |
| usage_value | decimal | 12 |
| usage_unit | string | instance-hours |

**`bronze/voos.csv`** (~1.792 linhas = 4 clientes x 448 registros)

| Coluna | Tipo | Exemplo |
|---|---|---|
| record_id | string (uuid) | 9c1d... |
| timestamp_utc | ISO 8601 | 2026-09-01T06:00:00Z |
| client_id | string | alpha |
| flights | inteiro | 118 |

Imperfeições opcionais (recomendado, para a Silver ter o que tratar): ~0,5% de linhas duplicadas, ~0,5% de valores nulos e 1 ou 2 registros ausentes no período.
