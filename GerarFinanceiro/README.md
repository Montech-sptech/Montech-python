# Integracao por Dominio (Financeiro x Servidores)

Este README mostra, de forma visual, como integrar as ETLs com roteamento por dominio e processamento incremental, evitando timeout na Lambda e regressao no fluxo ja existente.

## Visao geral da arquitetura

```text
Gerador / Extracao
        |
        | POST (filename)
        v
   lambda_ingest
        |
        v
      S3 01-bronze
        |
        +--> .../<idEmpresa>/<idAeroporto>/servidores/...   -> lambda_bronze2silver_servidores
        |
        +--> .../<idEmpresa>/<idAeroporto>/financeiro/...   -> lambda_bronze2silver_financeiro
                                                           |
                                                           v
                                                     S3 02-silver
                                                           |
                                +--------------------------+--------------------------+
                                |                                                     |
                                v                                                     v
                  lambda_silver2gold_servidores                      lambda_silver2gold_financeiro
                                |                                                     |
                                v                                                     v
                           S3 03-gold                                          S3 03-gold
```

## Roteamento por dominio

A regra vem do proprio caminho S3:

- `servidores`: `01-bronze/<idEmpresa>/<idAeroporto>/servidores/...`
- `financeiro`: `01-bronze/<idEmpresa>/<idAeroporto>/financeiro/...`

### Fluxo visual de decisao

```text
Evento S3 chegou
     |
     v
Key comeca com 01-bronze/? ---- nao ---> ignora
     |
    sim
     |
     v
segmento [3] da key
  |                |
  | servidores     | financeiro
  v                v
processa ETL S     processa ETL F
```

## Processamento incremental (essencial)

Em vez de reprocessar o mes inteiro a cada evento:

1. Processar somente o arquivo alterado (ou somente o dia impactado).
2. Gerar/atualizar apenas a particao correspondente no `02-silver`.
3. No `03-gold`, recalcular apenas o periodo afetado (ex.: `YYYY-MM` do arquivo).
4. Manter idempotencia: se o mesmo arquivo chegar de novo, o resultado final deve permanecer igual.

### Comparacao rapida

| Estrategia | Custo | Tempo | Risco de timeout |
|---|---:|---:|---:|
| Reprocessar tudo | Alto | Alto | Alto |
| Incremental por arquivo/particao | Baixo | Baixo | Baixo |

## Contrato de chave S3 (financeiro)

Para o `gerar_financeiro_loop.py`, a chave enviada para a `lambda_ingest` deve seguir:

```text
01-bronze/<idEmpresa>/<idAeroporto>/financeiro/<nome_do_arquivo>.csv
```

Exemplo:

```text
01-bronze/1/2/financeiro/awsCusto_2026-12.csv
```

> No S3, a pasta `financeiro/` nao precisa ser criada manualmente; ela aparece quando a key e gravada.

## Boas praticas para nao passar de 1 minuto

- Configurar trigger por prefixo de dominio (`.../financeiro/` separado de `.../servidores/`).
- Evitar leitura de muitos arquivos por evento; processar somente o necessario.
- Evitar chamadas externas desnecessarias dentro da Lambda em caminho quente.
- Definir timeout e memoria coerentes com carga real (com margem).
- Registrar metrica de duracao e contagem de reprocessamentos.

## Modelo minimo de handler com roteamento

```python
def lambda_handler(event, context):
    for record in event.get("Records", []):
        key = record["s3"]["object"]["key"]
        partes = key.split("/")

        if len(partes) < 5 or partes[0] != "01-bronze":
            continue

        dominio = partes[3]
        if dominio == "servidores":
            processar_servidores_incremental(key)
        elif dominio == "financeiro":
            processar_financeiro_incremental(key)
        else:
            continue
```

## Checklist de implantacao

- [ ] Trigger do S3 separado por dominio (ou roteamento robusto no handler)
- [ ] Validacao do formato da key antes de processar
- [ ] ETL incremental em bronze -> silver
- [ ] ETL incremental em silver -> gold
- [ ] Idempotencia validada com reenvio do mesmo arquivo
- [ ] CloudWatch com alarmes de duracao/erro
