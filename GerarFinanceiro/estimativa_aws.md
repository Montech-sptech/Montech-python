# Estimativa AWS – Calculadora de Preços

- **Data de exportação:** 01/12/2026
- **Idioma:** Português
- **URL da estimativa:** https://calculator.aws/#/estimate?id=00ad4fcc0053f971a17e3daef8c6f8267562f792

## Resumo da estimativa

| Custo inicial | Custo mensal | Custo total de 12 meses |
|---:|---:|---:|
| 0,00 USD | 112,50 USD | 1.350,00 USD |

## Estimativa detalhada

### 1. Amazon Simple Storage Service (S3)

- **Descrição:** datalake
- **Região:** South America (São Paulo)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 0,23 USD
- **Configuração:**
  - Armazenamento S3 Standard: 10 GB por mês
  - Tamanho médio de objetos do S3 Standard: 10 KB
  - Solicitações PUT, COPY, POST, LIST para S3 Standard: 300.000
  - GET, SELECT e todas as outras solicitações do S3 Standard: 475.200
  - Dados verificados pelo S3 Select: 0 GB por mês
  - Dados retornados pelo S3 Select: 0 GB por mês

### 2. Amazon EC2

- **Descrição:** Homologação e Produção
- **Região:** South America (São Paulo)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 70,14 USD
- **Configuração:**
  - Locação: Instâncias compartilhadas
  - Sistema operacional: Linux
  - Carga de trabalho: Consistent, número de instâncias: 2
  - Instância EC2: t3.small
  - Estratégia de preço: On-Demand (utilização: 100 % por mês)
  - Monitoramento: desabilitado
  - EBS: 20 GB
  - DT Entrada: não selecionado (0 TB por mês)
  - DT Saída: Internet (100 GB por mês)
  - DT Intrarregião: 0 TB por mês

### 3. AWS Lambda – BronzeToSilver

- **Região:** South America (São Paulo)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 16,58 USD
- **Configuração:**
  - Arquitetura: x86
  - Modo de invocação: Em buffer
  - Número de solicitações: 3 por minuto
  - Armazenamento temporário alocado: 1024 MB

### 4. AWS Lambda – Captura

- **Região:** South America (São Paulo)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 1,67 USD
- **Configuração:**
  - Arquitetura: x86
  - Modo de invocação: Em buffer
  - Número de solicitações: 3 por minuto
  - Armazenamento temporário alocado: 512 MB

### 5. AWS Lambda – SilverToGold

- **Região:** South America (São Paulo)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 16,58 USD
- **Configuração:**
  - Arquitetura: x86
  - Modo de invocação: Em buffer
  - Número de solicitações: 3 por minuto
  - Armazenamento temporário alocado: 1024 MB

### 6. Amazon Virtual Private Cloud (VPC) – IPv4 público

- **Região:** US East (N. Virginia)
- **Grupo:** Nenhum grupo aplicado
- **Custo inicial:** 0,00 USD
- **Custo mensal:** 7,30 USD
- **Configuração:**
  - Endereços IPv4 públicos em uso: 2
  - Endereços IPv4 públicos inativos: 0

## Confirmação

A Calculadora de Preços da AWS fornece apenas uma estimativa das taxas da AWS e não inclui nenhuma taxa aplicável. As taxas reais dependem de vários fatores, inclusive do uso real dos serviços da AWS.

## Custo por minuto

**Premissa:** mês de 730 horas (padrão da AWS), ou seja, 730 × 60 = **43.800 minutos por mês**. Custo por minuto = custo mensal ÷ 43.800.

| Serviço | Descrição | Custo mensal (USD) | Custo por minuto (USD) |
|---|---|---:|---:|
| Amazon S3 | datalake | 0,23 | 0,0000053 |
| Amazon EC2 | Homologação e Produção | 70,14 | 0,0016014 |
| AWS Lambda | BronzeToSilver | 16,58 | 0,0003785 |
| AWS Lambda | Captura | 1,67 | 0,0000381 |
| AWS Lambda | SilverToGold | 16,58 | 0,0003785 |
| Amazon VPC | IPv4 público | 7,30 | 0,0001667 |
| **Total** | | **112,50** | **0,0025685** |

## Justificativa de acumulo do S3 na simulacao

- Para os dados gerados no projeto, o custo de `S3` e tratado como acumulativo ao longo do tempo.
- Justificativa: os dados historicos continuam armazenados e podem seguir sendo lidos/reprocessados em meses futuros; portanto, o volume armazenado nao volta para zero na virada do mes.
- Regra aplicada no simulador: o custo de `S3` acumula linearmente pela taxa por minuto da estimativa (`0,23 / 43.800` USD por minuto), sem reset mensal.
- O saldo acumulado ate o fim do mes anterior e carregado para o mes seguinte de forma rateada ao longo das janelas do mes, preservando o total mensal e evitando pico apenas no dia 1.
