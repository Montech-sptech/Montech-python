# MonTech · Especificação da ETL (Datalake Medalhão)

Complemento do documento de geração de dados. Descreve o tratamento da Bronze para a Silver (CSV) e o cálculo financeiro da Silver para a Gold (JSON).

## Parâmetros usados na ETL

| Parâmetro | Valor |
|---|---|
| Período dos dados | 01/08/2026 até o dia atual (agosto é só o mês anterior de setembro) |
| Equipe | R$ 10.000,00 por mês, fixo |
| Câmbio (parâmetro) | USD_BRL = 5,40 (equipe = US$ 1.851,85/mês) |
| Margem | 15% sobre (AWS + equipe), cobre funcionários e lucro |
| Rateio | Proporcional ao consumo (voos) |

Orçamento mensal por cliente (parâmetro, ~20% acima do gasto esperado):

| Cliente | Gasto esperado (US$/mês) | Orçamento (US$/mês) |
|---|---|---|
| alpha | ~1.080 | 1.300 |
| beta | ~570 | 700 |
| gamma | ~380 | 460 |
| delta | ~190 | 230 |

## 1. Silver (CSV, limpo e agregado por dia)

Tratamento: remover duplicatas (timestamp + service/client_id), descartar nulos e negativos, converter tipos, tratar registros ausentes (interpolar ou sinalizar em `n_registros` < 4) e agregar por dia.

**`silver/aws_diario.csv`**: `date, service, aws_cost_usd, n_registros`

**`silver/voos_diario.csv`**: `date, client_id, flights, n_registros`

## 2. Gold (JSON, cálculo financeiro e KPIs)

### Fórmulas (por dia, por cliente)

```
share_cliente     = voos_cliente_dia / voos_totais_dia
aws_dia           = soma do custo AWS de todos os serviços no dia
equipe_dia_usd    = (10.000 / USD_BRL) / dias_do_mes
gasto_cliente_dia = (aws_dia + equipe_dia_usd) x share_cliente x 1,15
```

Rateio proporcional ao consumo (voos). Os valores mensais são a soma dos dias.

### Ordem de grandeza esperada

- Total cobrado da plataforma: (82,10 + 1.851,85) x 1,15 ≈ **US$ 2.224/mês**.
- Alpha (~49%): ≈ **US$ 1.080/mês**, ≈ US$ 36/dia, ≈ **US$ 0,10 por voo**.
- A equipe representa ~96% do custo base, e a AWS é pouco relevante no total.

### Arquivos

Um JSON por cliente por mês: `gold/{client_id}/{AAAA-MM}.json`. São 16 arquivos (4 clientes x 4 meses: 2026-08, 2026-09, 2026-10, 2026-11).

```json
{
  "client_id": "alpha",
  "periodo": "2026-11",
  "mes_fechado": false,
  "data_referencia": "2026-11-20",
  "dias_no_mes": 30,
  "dias_decorridos": 20,
  "dias_restantes": 10,
  "pct_mes_decorrido": 66.7,
  "orcamento_mensal_usd": 1300.00,
  "gasto_mes_usd": 0.00,
  "orcamento_consumido_pct": 0.0,
  "projecao_fechamento_usd": 0.00,
  "projecao_consumo_pct": 0.0,
  "folga_projetada_usd": 0.00,
  "gasto_mes_anterior_usd": 0.00,
  "variacao_vs_mes_anterior_usd": 0.00,
  "variacao_vs_mes_anterior_pct": 0.0,
  "gasto_medio_diario_usd": 0.00,
  "variacao_media_diaria_pct": 0.0,
  "voos_mes": 0,
  "voos_mes_anterior_mesmo_periodo": 0,
  "variacao_voos_pct": 0.0,
  "custo_por_voo_usd": 0.00,
  "dia_mais_caro": {"dia": 0, "valor_usd": 0.00},
  "dia_mais_barato": {"dia": 0, "valor_usd": 0.00},
  "composicao": [
    {"categoria": "Servidor da aplicação", "valor_usd": 0.00, "pct": 0.0}
  ],
  "serie_diaria": [
    {"dia": 1, "gasto_usd": 0.00, "acumulado_usd": 0.00, "voos": 0}
  ],
  "mes_anterior_acumulado": [0.00],
  "projecao_serie": [
    {"dia": 20, "acumulado_usd": 0.00}
  ]
}
```

### Regras dos KPIs

- **Percentuais do orçamento:** `orcamento_consumido_pct` = gasto do mês ÷ orçamento. `projecao_consumo_pct` = projeção ÷ orçamento. `folga_projetada_usd` = orçamento − projeção.
- **Projeção:** `projecao_fechamento_usd` = acumulado até hoje + média diária x dias restantes.
- **Linha de projeção do gráfico:** `projecao_serie` começa no dia de referência (para ligar à linha real) e vai até o último dia do mês, com acumulado = acumulado de hoje + média diária x (dia − hoje).
- **Variação vs. mês anterior:** `variacao_vs_mes_anterior_usd` = projeção − gasto do mês anterior, e o `_pct` é essa diferença ÷ gasto do mês anterior.
- **Variação da média diária:** média diária atual vs. média diária do mês anterior (total ÷ dias do mês).
- **Variação de voos:** voos acumulados até o dia de referência vs. voos acumulados do mês anterior até o mesmo dia, em `voos_mes_anterior_mesmo_periodo`.
- **Custo por voo:** gasto do mês ÷ voos do mês do cliente.
- **Derivados de calendário:** `dias_restantes` = dias_no_mes − dias_decorridos. `pct_mes_decorrido` = dias_decorridos ÷ dias_no_mes x 100.

### Meses fechados e primeiro mês

- **Mês fechado** (`mes_fechado: true`): `dias_decorridos` = `dias_no_mes`, `dias_restantes` = 0, `projecao_fechamento_usd` = gasto do mês, `projecao_serie` = `[]`. As variações comparam total vs. total.
- **Agosto/2026** não tem mês anterior: todos os campos de comparação (`gasto_mes_anterior_usd`, as variações, `voos_mes_anterior_mesmo_periodo` e `mes_anterior_acumulado`) ficam `null`, e o dashboard deve tratar isso (ex.: exibir "–").

### Alinhamento do mês anterior

`mes_anterior_acumulado` sempre tem `dias_no_mes` posições do mês atual:

- Mês anterior mais longo (ex.: outubro com 31 dias vs. novembro com 30): corta o último dia.
- Mês anterior mais curto (ex.: setembro com 30 dias vs. outubro com 31): repete o último valor acumulado para completar.

### Composição do custo (pizza)

| Categoria do dashboard | Valor |
|---|---|
| Servidor da aplicação | Custo AWS do EC2 rateado ao cliente |
| Tratamento e processamento dos dados | Custo AWS das 3 Lambdas rateado ao cliente |
| Armazenamento dos dados coletados | Custo AWS do S3 rateado ao cliente |
| Equipe e margem (nova categoria) | Gasto do cliente − soma das 3 categorias AWS (equipe rateada + 15%) |

As categorias AWS entram a custo, sem margem. As quatro categorias somam o `gasto_mes_usd`, e `pct` soma 100. Banco de dados, Transferência de dados e Outros não existem na estimativa e ficam fora, a menos que sejam adicionadas.

## 3. Mapeamento dashboard → dado

| Elemento do dashboard | Campo no Gold |
|---|---|
| Gasto no mês + selo "% do orçamento" | gasto_mes_usd, orcamento_consumido_pct |
| "com 66,7% do mês decorrido (dia 20 de 30)" | pct_mes_decorrido, dias_decorridos, dias_no_mes |
| Projeção de fechamento + selo "% do orçamento" | projecao_fechamento_usd, projecao_consumo_pct |
| "folga de US$ ... · 10 dias para o fechamento" | folga_projetada_usd, dias_restantes |
| Variação vs. mês anterior (%) | variacao_vs_mes_anterior_pct |
| Selo "−US$ 1.417" e "vs. US$ 46.514 em outubro" | variacao_vs_mes_anterior_usd, gasto_mes_anterior_usd |
| Gasto médio diário + selo (%) | gasto_medio_diario_usd, variacao_media_diaria_pct |
| "6.764 voos no mês (+0,6%)" | voos_mes, variacao_voos_pct |
| Gráfico: linhas "Atual" e "Mês anterior" | serie_diaria[].acumulado_usd, mes_anterior_acumulado |
| Gráfico: linha tracejada "Projeção" | projecao_serie |
| Gráfico: linha de orçamento | orcamento_mensal_usd |
| Pizza "O que compõe o custo" | composicao[] |
| Orçamento mensal (topo) | orcamento_mensal_usd |
| Baixar relatório do último mês | JSON Gold do último mês fechado (outubro, no dia 20/11) |
| Histórico de relatórios | Todos os JSON Gold do cliente, um por mês |

## 4. Estrutura de pastas

```
datalake/
  bronze/  aws_custos.csv, voos.csv
  silver/  aws_diario.csv, voos_diario.csv
  gold/    {client_id}/{AAAA-MM}.json
```
