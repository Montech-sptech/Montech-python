# MonTech · Especificação da ETL (Datalake Medalhão)

Complemento do documento de geração de dados. Descreve o tratamento da Bronze para a Silver (CSV) e o cálculo financeiro da Silver para a Gold (JSON).

## 1. Silver (CSV, limpo e no mesmo formato do Bronze)

Tratamento: manter os mesmos registros de entrada, removendo apenas linhas com campos faltando ou com valor nulo (`null`, `none`, `nan`, vazio etc.).

**`silver/awsCustoDiario_YYYY-MM.csv`**: mesmas colunas do Bronze

## 2. Gold (JSON, cálculo financeiro e KPIs)

### Fórmulas (por dia, por aeroporto)

```
aws_dia            = soma do custo AWS de todos os serviços no dia
gasto_aeroporto_dia = aws_dia
```

Os valores mensais são a soma dos dias.

### Ordem de grandeza esperada

- Total da plataforma: próximo do custo AWS agregado mensal.
- Aeroportos com mais atividade operacional tendem a concentrar mais custo de processamento e servidor.

### Arquivos

Um JSON por aeroporto por mês: `gold/{idEmpresa}/{idAeroporto}/{AAAA-MM}.json`.

```json
{
  "idEmpresa": 1,
  "idAeroporto": 2,
  "codigoAeroporto": "CGH",
  "client_id": "CGH",
  "periodo": "2026-11",
  "mes_fechado": false,
  "data_referencia": "2026-11-20",
  "dias_no_mes": 30,
  "dias_decorridos": 20,
  "dias_restantes": 10,
  "pct_mes_decorrido": 66.7,
  "orcamento_mensal_brl": 1300.00,
  "gasto_mes_brl": 0.00,
  "orcamento_consumido_pct": 0.0,
  "projecao_fechamento_brl": 0.00,
  "projecao_consumo_pct": 0.0,
  "folga_projetada_brl": 0.00,
  "gasto_mes_anterior_brl": 0.00,
  "variacao_vs_mes_anterior_brl": 0.00,
  "variacao_vs_mes_anterior_pct": 0.0,
  "gasto_medio_diario_brl": 0.00,
  "valor_media_dia_mes_anterior_brl": 0.00,
  "variacao_media_diaria_pct": 0.0,
  "dia_mais_caro": {"dia": 0, "valor_brl": 0.00},
  "dia_mais_barato": {"dia": 0, "valor_brl": 0.00},
  "composicao": [
    {"categoria": "Servidor", "valor_brl": 0.00, "pct": 0.0}
  ],
  "serie_diaria": [
    {"dia": 1, "gasto_brl": 0.00, "acumulado_brl": 0.00}
  ],
  "mes_anterior_acumulado": [0.00],
  "projecao_serie": [
    {"dia": 20, "acumulado_brl": 0.00}
  ]
}
```

### Regras dos KPIs

- **Percentuais do orçamento:** `orcamento_consumido_pct` = gasto do mês ÷ orçamento. `projecao_consumo_pct` = projeção ÷ orçamento. `folga_projetada_brl` = orçamento − projeção.
- **Projeção:** `projecao_fechamento_brl` = acumulado até hoje + média diária x dias restantes.
- **Linha de projeção do gráfico:** `projecao_serie` começa no dia de referência (para ligar à linha real) e vai até o último dia do mês, com acumulado = acumulado de hoje + média diária x (dia − hoje).
- **Variação vs. mês anterior:** `variacao_vs_mes_anterior_brl` = projeção − gasto do mês anterior, e o `_pct` é essa diferença ÷ gasto do mês anterior.
- **Variação da média diária:** média diária atual vs. média diária do mês anterior (total ÷ dias do mês).
- **Média diária do mês anterior:** incluir `valor_media_dia_mes_anterior_brl` para consumo direto no dashboard.
- **Derivados de calendário:** `dias_restantes` = dias_no_mes − dias_decorridos. `pct_mes_decorrido` = dias_decorridos ÷ dias_no_mes x 100.

### Meses fechados e primeiro mês

- **Mês fechado** (`mes_fechado: true`): `dias_decorridos` = `dias_no_mes`, `dias_restantes` = 0, `projecao_fechamento_brl` = gasto do mês, `projecao_serie` = `[]`. As variações comparam total vs. total.
- **Agosto/2026** não tem mês anterior: todos os campos de comparação (`gasto_mes_anterior_brl`, as variações, `valor_media_dia_mes_anterior_brl` e `mes_anterior_acumulado`) ficam `null`, e o dashboard deve tratar isso (ex.: exibir "-").

### Alinhamento do mês anterior

`mes_anterior_acumulado` sempre tem `dias_no_mes` posições do mês atual:

- Mês anterior mais longo (ex.: outubro com 31 dias vs. novembro com 30): corta o último dia.
- Mês anterior mais curto (ex.: setembro com 30 dias vs. outubro com 31): repete o último valor acumulado para completar.

### Composição do custo (pizza)

| Categoria do dashboard | Valor |
|---|---|
| Processamento | Custo AWS das 3 Lambdas |
| Servidor | Custo AWS do EC2 |
| Armazenamento | Custo AWS do S3 |
As tres categorias somam o `gasto_mes` e `pct` soma 100.

## 3. Mapeamento dashboard → dado

| Elemento do dashboard | Campo no Gold |
|---|---|
| Gasto no mês + selo "% do orçamento" | gasto_mes_brl, orcamento_consumido_pct |
| "com 66,7% do mês decorrido (dia 20 de 30)" | pct_mes_decorrido, dias_decorridos, dias_no_mes |
| Projeção de fechamento + selo "% do orçamento" | projecao_fechamento_brl, projecao_consumo_pct |
| "folga projetada · 10 dias para o fechamento" | folga_projetada_brl, dias_restantes |
| Variação vs. mês anterior (%) | variacao_vs_mes_anterior_pct |
| Selo de comparação com mês anterior | variacao_vs_mes_anterior_brl, gasto_mes_anterior_brl |
| Gasto médio diário + selo (%) | gasto_medio_diario_brl, variacao_media_diaria_pct |
| Média diária do mês anterior (valor) | valor_media_dia_mes_anterior_brl |
| Gráfico: linhas "Atual" e "Mês anterior" | serie_diaria[].acumulado_brl, mes_anterior_acumulado |
| Gráfico: linha tracejada "Projeção" | projecao_serie |
| Gráfico: linha de orçamento | orcamento_mensal_brl |
| Pizza "O que compõe o custo" | composicao[] |
| Orçamento mensal (topo) | orcamento_mensal_brl |
| Baixar relatório do último mês | JSON Gold do último mês fechado |
| Histórico de relatórios | Todos os JSON Gold do aeroporto, um por mês |

## 4. Estrutura de pastas

```
datalake/
  bronze/  awsCusto_YYYY-MM.csv
  silver/  awsCustoDiario_YYYY-MM.csv
  gold/    {idEmpresa}/{idAeroporto}/{AAAA-MM}.json
```
