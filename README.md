# Montech-backend

Este repositório tem como fim a organização do backend do projeto, onde utilizaremos Java e Python.

---

## Sumário

1. [Pré-requisitos](#pré-requisitos)
2. [Configuração das bibliotecas](#configuração-das-bibliotecas)
3. [Configuração do MySQL e da URL da Lambda](#configuração-do-mysql-e-da-url-da-lambda)
4. [Configuração na AWS (Lambdas, Layer e S3)](#configuração-na-aws-lambdas-layer-e-s3)
5. [Frequência de coleta](#frequência-de-coleta)
6. [Inicialização](#inicialização)
7. [Problemas comuns](#problemas-comuns)

---

## Pré-requisitos

- Python 3.9 ou superior
- Banco MySQL acessível, com as tabelas `usuario`, `servidor`, `componente` e `servidorcomponente`
- Arquivo `.env` com as credenciais do banco (veja abaixo)
- URL da função Lambda configurada no script (veja abaixo)
- Os arquivos `Script_Extracao.py` e `Organizador.py` **na mesma pasta**
- Windows: terminal executado como **Administrador** (necessário para ler a temperatura da CPU)
- Para a configuração na AWS: conta AWS com acesso ao console, ao bucket S3 do projeto e a uma máquina EC2 com Docker (usada para gerar a Layer)

---

## Configuração das bibliotecas

Faça o download das bibliotecas utilizando o pip.

Comando para baixar todas de uma vez:

```bash
pip install -r requirements.txt
```

Comando para baixar uma biblioteca específica:

```bash
pip install nome_da_biblioteca
```

---

## Configuração do MySQL e da URL da Lambda

Crie um arquivo `.env` na raiz do projeto, copie e cole o template abaixo e preencha com as suas credenciais (e a URL da sua Lambda):

```env
DB_HOST=localhost
DB_USER=UserBanco
DB_PASSWORD=SenhaUser
DB_NAME=NomeDataBase
URL_LAMBDA=https://<id-da-funcao>.lambda-url.us-east-1.on.aws/
```

O `Script_Extracao.py` lê a variável `URL_LAMBDA` do `.env`:

```python
URL_LAMBDA = os.getenv("URL_LAMBDA", "https://<id-da-funcao>.lambda-url.us-east-1.on.aws/")
```

Cole a URL sem espaços no início ou no fim.

---

## Configuração na AWS (Lambdas, Layer e S3)

Região utilizada em todo o projeto: **us-east-1 (N. Virgínia)**.
Nos nomes abaixo, substitua `SEU_BUCKET` pelo nome do bucket do projeto (exemplo: `montech-datalake-4333`).

Pacote de código: todas as funções usam o mesmo arquivo `functions_lambda.zip`, que deve conter:

- `lambda_ingest.py`
- `lambda_bronze2silver.py`
- `lambda_silver2gold.py`
- `lambda_financeiro_bronze2silver.py`
- `lambda_financeiro_silver2gold.py`
- `etl_bronze2silver.py`
- `etl_silver2gold.py`
- pasta `GerarFinanceiro/` (para import do ETL financeiro Silver->Gold)

### Passo 1. Criar a Lambda de ingestão (`montech-ingest`)

**Caminho:** Console AWS → **Lambda** → **Funções** → **Criar função**

1. Selecione **Criar do zero**.
2. **Nome da função:** `montech-ingest`
3. **Runtime:** Python 3.14
4. **Arquitetura:** x86_64
5. Clique em **Criar função**.

**Enviar o código** — Na função: aba **Código** → botão **Carregar de** → **Arquivo .zip** → selecione `functions_lambda.zip` → **Salvar**.

**Configurar o handler** — Na função: aba **Código** → seção **Configurações de runtime** → **Editar** → **Handler:** `lambda_ingest.lambda_handler` → **Salvar**.

**Configurar memória e timeout** — Na função: aba **Configuração** → **Configuração geral** → **Editar**:

| Configuração | Valor |
|---|---|
| Memória | 256 MB |
| Tempo limite (Timeout) | 30 segundos |

**Configurar a variável de ambiente** — Na função: aba **Configuração** → **Variáveis de ambiente** → **Editar** → **Adicionar variável de ambiente**:

| Chave | Valor |
|---|---|
| `NOME_BUCKET` | `SEU_BUCKET` |

### Passo 2. Criar a Function URL da `montech-ingest`

**Caminho:** Console AWS → **Lambda** → **Funções** → `montech-ingest` → aba **Configuração** → **URL da função** → **Criar URL da função**

1. **Tipo de autenticação:** `NONE`.
2. Clique em **Salvar**.
3. Copie a URL gerada, no formato `https://<id>.lambda-url.us-east-1.on.aws/`. Ela também aparece em **Visão geral da função** → **URL da função**.
4. Cole a URL na variável `URL_LAMBDA` do `.env` do coletor (veja a seção [Configuração do MySQL e da URL da Lambda](#configuração-do-mysql-e-da-url-da-lambda)).

### Passo 3. Construir a Layer Python (pandas, numpy e pytz)

**Onde executar:** terminal da EC2 (com Docker instalado).

1. Crie a pasta de trabalho:

```bash
mkdir -p ~/montech-lambda-layer/python
```

2. Instale as bibliotecas dentro da pasta, usando a imagem oficial da Lambda:

```bash
docker run --rm \
  -v "$HOME/montech-lambda-layer:/var/task" \
  public.ecr.aws/lambda/python:3.14 \
  /bin/sh -c \
  'python -m pip install pandas numpy pytz -t /var/task/python'
```

3. Compacte a pasta:

```bash
cd ~/montech-lambda-layer
zip -qr montech-pandas-py314.zip python
```

4. Envie o ZIP para o bucket:

```bash
aws s3 cp montech-pandas-py314.zip \
  s3://SEU_BUCKET/dependencias/
```

5. Crie a Layer.

**Caminho:** Console AWS → **Lambda** → **Camadas** (menu lateral) → **Criar camada**

| Campo | Valor |
|---|---|
| Nome | `montech-python-dependencies` |
| Fazer upload | Arquivo .zip `montech-pandas-py314.zip` (ou o link do objeto no S3, em `dependencias/`) |
| Runtimes compatíveis | Python 3.14 |
| Arquiteturas compatíveis | x86_64 |

### Passo 4. Criar a Lambda Bronze → Silver (`montech-bronze2silver`)

**Caminho:** Console AWS → **Lambda** → **Funções** → **Criar função** → **Criar do zero**

1. **Nome da função:** `montech-bronze2silver`
2. **Runtime:** Python 3.14
3. **Arquitetura:** x86_64
4. Clique em **Criar função**.

Configure:

| Onde | Campo | Valor |
|---|---|---|
| **Código** → **Carregar de** → **Arquivo .zip** | Arquivo | `functions_lambda.zip` |
| **Código** → **Configurações de runtime** → **Editar** | Handler | `lambda_bronze2silver.lambda_handler` |
| **Configuração** → **Configuração geral** → **Editar** | Memória | 1024 MB |
| **Configuração** → **Configuração geral** → **Editar** | Timeout | 120 segundos |

**Variáveis de ambiente** — **Configuração** → **Variáveis de ambiente** → **Editar**:

| Chave | Valor |
|---|---|
| `NOME_BUCKET` | `SEU_BUCKET` |
| `PREFIXO_BRONZE` | `01-bronze` |
| `PREFIXO_SILVER` | `02-silver` |

**Anexar a Layer** — Na função: aba **Código** → role até a seção **Camadas** → **Adicionar uma camada** → **Camadas personalizadas** → selecione `montech-python-dependencies` e a versão mais recente → **Adicionar**.
Ao concluir, o diagrama em **Visão geral da função** mostra **Camadas (1)**.

### Passo 5. Criar a Lambda Silver → Gold (`montech-silver2gold`)

**Caminho:** Console AWS → **Lambda** → **Funções** → **Criar função** → **Criar do zero**

1. **Nome da função:** `montech-silver2gold`
2. **Runtime:** Python 3.14
3. **Arquitetura:** x86_64
4. Clique em **Criar função**.

Configure:

| Onde | Campo | Valor |
|---|---|---|
| **Código** → **Carregar de** → **Arquivo .zip** | Arquivo | `functions_lambda.zip` |
| **Código** → **Configurações de runtime** → **Editar** | Handler | `lambda_silver2gold.lambda_handler` |
| **Configuração** → **Configuração geral** → **Editar** | Memória | 1024 MB |
| **Configuração** → **Configuração geral** → **Editar** | Timeout | 120 segundos |

**Variáveis de ambiente** — **Configuração** → **Variáveis de ambiente** → **Editar**:

| Chave | Valor |
|---|---|
| `NOME_BUCKET` | `SEU_BUCKET` |
| `PREFIXO_SILVER` | `02-silver` |
| `PREFIXO_GOLD` | `03-gold` |

**Anexar a Layer** — Na função: aba **Código** → seção **Camadas** → **Adicionar uma camada** → **Camadas personalizadas** → `montech-python-dependencies` → **Adicionar**.

**Limitar a simultaneidade** — Na função: aba **Configuração** → **Simultaneidade e limitações de recursos** (Concurrency) → **Editar** → **Reservar simultaneidade** → valor **1** → **Salvar**.
### Passo 6. Criar a Lambda Financeiro Bronze -> Silver (`montech-financeiro-bronze2silver`)

Configure:

| Onde | Campo | Valor |
|---|---|---|
| **Código** -> **Carregar de** -> **Arquivo .zip** | Arquivo | `functions_lambda.zip` |
| **Código** -> **Configurações de runtime** -> **Editar** | Handler | `lambda_financeiro_bronze2silver.lambda_handler` |
| **Configuração** -> **Configuração geral** -> **Editar** | Memória | 512 MB |
| **Configuração** -> **Configuração geral** -> **Editar** | Timeout | 60 segundos |

Variaveis de ambiente:

| Chave | Valor |
|---|---|
| `NOME_BUCKET` | `SEU_BUCKET` |
| `PREFIXO_BRONZE` | `01-bronze` |
| `PREFIXO_SILVER` | `02-silver` |

### Passo 7. Criar a Lambda Financeiro Silver -> Gold (`montech-financeiro-silver2gold`)

Configure:

| Onde | Campo | Valor |
|---|---|---|
| **Código** -> **Carregar de** -> **Arquivo .zip** | Arquivo | `functions_lambda.zip` |
| **Código** -> **Configurações de runtime** -> **Editar** | Handler | `lambda_financeiro_silver2gold.lambda_handler` |
| **Configuração** -> **Configuração geral** -> **Editar** | Memória | 512 MB |
| **Configuração** -> **Configuração geral** -> **Editar** | Timeout | 60 segundos |

Variaveis de ambiente:

| Chave | Valor |
|---|---|
| `NOME_BUCKET` | `SEU_BUCKET` |
| `PREFIXO_SILVER` | `02-silver` |
| `PREFIXO_GOLD` | `03-gold` |
| `USD_BRL_FALLBACK` | `5.40` |

### Passo 8. Configurar os eventos do S3

**Caminho:** Console AWS → **S3** → bucket `SEU_BUCKET` → aba **Propriedades** → **Notificações de eventos** → **Criar notificação de evento**

Crie as notificacoes abaixo.

**Notificação 1: Bronze Componentes (`-components.csv`)**

| Campo | Valor |
|---|---|
| Nome do evento | `bronze-componentes-to-silver` |
| Prefixo | `01-bronze/` |
| Sufixo | `-components.csv` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-bronze2silver` |

**Notificação 2: Bronze Processos (`-processos.csv`)**

| Campo | Valor |
|---|---|
| Nome do evento | `bronze-processos-to-silver` |
| Prefixo | `01-bronze/` |
| Sufixo | `-processos.csv` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-bronze2silver` |

**Notificação 3: Bronze Chamados (`.json`)**

| Campo | Valor |
|---|---|
| Nome do evento | `bronze-chamados-to-silver` |
| Prefixo | `01-bronze/` |
| Sufixo | `.json` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-bronze2silver` |

**Notificação 4: Silver Componentes (`-components.csv`)**

| Campo | Valor |
|---|---|
| Nome do evento | `silver-componentes-to-gold` |
| Prefixo | `02-silver/` |
| Sufixo | `-components.csv` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-silver2gold` |

**Notificação 5: Silver Chamados (`.json`)**

| Campo | Valor |
|---|---|
| Nome do evento | `silver-chamados-to-gold` |
| Prefixo | `02-silver/` |
| Sufixo | `.json` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-silver2gold` |


**Notificacao 6: Financeiro Bronze -> Silver**

| Campo | Valor |
|---|---|
| Nome do evento | `financeiro-bronze-to-silver` |
| Prefixo | `01-bronze/` |
| Sufixo | `-financeiro.csv` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** -> `montech-financeiro-bronze2silver` |

**Notificacao 7: Financeiro Silver -> Gold**

| Campo | Valor |
|---|---|
| Nome do evento | `financeiro-silver-to-gold` |
| Prefixo | `02-silver/` |
| Sufixo | `-financeiro.csv` |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** -> `montech-financeiro-silver2gold` |

Padrao de nome esperado para financeiro:

- Bronze: `01-bronze/<idEmpresa>/<idAeroporto>/financeiro/awsCusto_YYYY-MM-financeiro.csv`
- Silver: `02-silver/<idEmpresa>/<idAeroporto>/financeiro/awsCustoDiario_YYYY-MM-financeiro.csv`

### Passo 9. Conferir a configuração

| O que conferir | Onde olhar |
|---|---|
| As 5 funcoes existem | Console AWS → **Lambda** → **Funções** |
| `montech-ingest` tem URL | **Visão geral da função** → **URL da função** (e **Camadas (0)**) |
| `montech-bronze2silver` tem gatilho S3 e Layer | **Visão geral da função** (bloco **S3** e **Camadas (1)**) e aba **Configuração** → **Gatilhos** |
| `montech-silver2gold` tem gatilho S3 e Layer | **Visão geral da função** (bloco **S3** e **Camadas (1)**) e aba **Configuração** → **Gatilhos** |
| Lambdas financeiras com gatilho S3 | **Visão geral da função** de `montech-financeiro-bronze2silver` e `montech-financeiro-silver2gold` |
| Os arquivos do código estão na função | Aba **Código** → explorador de arquivos: `lambda_ingest.py`, `lambda_bronze2silver.py`, `lambda_silver2gold.py`, `lambda_financeiro_bronze2silver.py`, `lambda_financeiro_silver2gold.py` e pasta `GerarFinanceiro/` |
| Os eventos do S3 existem | **S3** → bucket → **Propriedades** → **Notificações de eventos** |

---

## Frequência de coleta

Ajustada no topo do `Script_Extracao.py`:

| Constante | O que controla |
|---|---|
| `INTERVALO_AMOSTRA_SEGUNDOS` | De quanto em quanto tempo as métricas são lidas |
| `INTERVALO_REGISTRO_SEGUNDOS` | De quanto em quanto tempo um registro é gravado (média das amostras da janela) |
| `TIMEOUT_LAMBDA_SEGUNDOS` | Tempo máximo de espera pela resposta da Lambda |

---

## Inicialização

Para iniciar no Windows (execute o cmd como **ADM** para funcionar a captura):

```bash
python Script_Extracao.py
python Script_tratamento.py
```

Para iniciar no Linux:

```bash
python3 Script_Extracao.py
python3 Script_tratamento.py
```

Ao iniciar, o script pede:

1. **Email** e **senha** do usuário cadastrado no banco.
2. **Token do servidor** que será monitorado.

Para encerrar, use `Ctrl+C`. O script tenta reenviar os arquivos pendentes antes de sair.

> Credenciais da AWS: a extração não precisa delas, pois o envio é feito pela Lambda. Se o `Script_tratamento.py` acessar o S3 diretamente, configure as credenciais da AWS no usuário (ADM no Windows) que executa esse script.

---

## Problemas comuns

| Mensagem ou sintoma | Causa provável |
|---|---|
| `URL can't contain control characters` | Espaço ou quebra de linha na `URL_LAMBDA` |
| `URL_LAMBDA não foi configurada` | A constante `URL_LAMBDA` está vazia |
| `Falha ao enviar ...` | Lambda fora do ar, URL incorreta ou sem rede. O arquivo continua local e é reenviado depois |
| Resposta HTTP 403 | Function URL com autenticação que bloqueia a requisição (confira o tipo de autenticação em **Configuração** → **URL da função**) |
| `No module named 'pandas'` (ou `pytz`) no CloudWatch | Layer `montech-python-dependencies` não anexada à Lambda (**Código** → **Camadas**) |
| Arquivo chega no `01-bronze/` mas nada aparece no `02-silver/` | Gatilho S3 ausente ou com prefixo errado (**S3** → **Propriedades** → **Notificações de eventos**) |
| Temperatura da CPU vazia | No Windows, terminal sem permissão de Administrador, ou a máquina não expõe o sensor |
| `Erro ao conectar ao banco de dados` | Credenciais do `.env` incorretas ou MySQL inacessível |
| `Servidor sem empresa/aeroporto definido` | O token não tem empresa e aeroporto vinculados no banco |
