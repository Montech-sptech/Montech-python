# financeiroLambda

Guia rapido para subir o fluxo financeiro em Lambdas separadas por dominio, com processamento incremental.

## 1) Arquivos que vao para a AWS

Inclua no pacote da Lambda:

- `lambda_ingest.py`
- `lambda_financeiro_bronze2silver.py`
- `lambda_financeiro_silver2gold.py`
- pasta `GerarFinanceiro/` (necessaria para import de `etl_financeiroSilverToGold.py`)

## 2) Lambdas e handlers

Crie 3 funcoes:

1. Ingest (`montech-ingest`)
   - Handler: `lambda_ingest.lambda_handler`
2. Financeiro Bronze -> Silver (`montech-financeiro-bronze2silver`)
   - Handler: `lambda_financeiro_bronze2silver.lambda_handler`
3. Financeiro Silver -> Gold (`montech-financeiro-silver2gold`)
   - Handler: `lambda_financeiro_silver2gold.lambda_handler`

## 3) Variaveis de ambiente

### Ingest

- `NOME_BUCKET=<seu-bucket>`
- `PREFIXO_BRONZE=01-bronze`

### Financeiro Bronze -> Silver

- `NOME_BUCKET=<seu-bucket>`
- `PREFIXO_BRONZE=01-bronze`
- `PREFIXO_SILVER=02-silver`

### Financeiro Silver -> Gold

- `NOME_BUCKET=<seu-bucket>`
- `PREFIXO_SILVER=02-silver`
- `PREFIXO_GOLD=03-gold`
- `USD_BRL_FALLBACK=5.40`
- `ORCAMENTO_TOTAL_MENSAL_USD=2690.0`
- `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_PORT` (para buscar `gastoVariavelPretendido`)

## 4) Triggers S3 (separados por dominio)

Configure notificacoes do bucket para cada Lambda:

### Trigger do financeiro bronze -> silver

- Evento: `ObjectCreated` 
- Prefixo: `01-bronze/`
- Sufixo: `.csv`

> A Lambda filtra no codigo para processar apenas chaves com dominio `financeiro`:
`01-bronze/<idEmpresa>/<idAeroporto>/financeiro/*.csv`

### Trigger do financeiro silver -> gold

- Evento: `ObjectCreated`
- Prefixo: `02-silver/`
- Sufixo: `.csv`

> A Lambda filtra no codigo para processar apenas:
`02-silver/<idEmpresa>/<idAeroporto>/financeiro/awsCustoDiario_YYYY-MM.csv`

## 5) Caminhos gerados no S3

### Entrada (ingest)

`01-bronze/<idEmpresa>/<idAeroporto>/financeiro/awsCusto_YYYY-MM.csv`

### Silver (incremental por deduplicacao)

`02-silver/<idEmpresa>/<idAeroporto>/financeiro/awsCustoDiario_YYYY-MM.csv`

### Gold

`03-gold/financeiro/<idEmpresa>/<idAeroporto>/YYYY-MM.json`

## 6) Como funciona o incremental

- O gerador envia novamente o CSV mensal.
- A Lambda bronze->silver remove linhas invalidas e adiciona apenas linhas novas (chave `timestamp_utc + service`).
- Se nao houver novidade, ela nao reescreve a Silver.
- A Lambda silver->gold recalcula apenas o mes do arquivo que disparou o evento (e consulta mes anterior para variacoes).

## 7) Ajuste no gerador local

O `GerarFinanceiro/gerar_financeiro.py` ja envia para ingest no caminho de dominio financeiro:

`01-bronze/<idEmpresa>/<idAeroporto>/financeiro/<arquivo.csv>`

Necessario no `.env` local:

- `URL_LAMBDA=<Function URL da ingest>`

## 8) Validacao rapida

1. Rode `GerarFinanceiro/gerar_financeiro.py` por alguns ciclos.
2. Verifique se entrou em `01-bronze/.../financeiro/`.
3. Confirme arquivos em `02-silver/.../financeiro/`.
4. Confirme JSON em `03-gold/financeiro/...`.
5. No CloudWatch, valide duracao e erros das 3 funcoes.
