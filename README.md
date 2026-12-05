# Montech-backend

Este repositório tem como fim a organização do backend do projeto, onde utilizaremos Java e Python.

---

## Sumário

1. [Visão geral da extração](#visão-geral-da-extração)
2. [Pré-requisitos](#pré-requisitos)
3. [Configuração das bibliotecas](#configuração-das-bibliotecas)
4. [Configuração do MySQL e da URL da Lambda](#configuração-do-mysql-e-da-url-da-lambda)
5. [Configuração na AWS (Lambdas, Layer e S3)](#configuração-na-aws-lambdas-layer-e-s3)
6. [Organização dos arquivos](#organização-dos-arquivos)
7. [Frequência de coleta](#frequência-de-coleta)
8. [Inicialização](#inicialização)
9. [Problemas comuns](#problemas-comuns)

---

## Visão geral da extração

O `Script_Extracao.py` monitora um servidor 24/7. O fluxo é:

1. Conecta ao banco MySQL.
2. Faz o login do usuário (email e senha).
3. Pede o **token do servidor** e busca no banco os componentes selecionados para ele.
4. Em loop, amostra as métricas (CPU, RAM, disco, rede, temperatura, processos...) e grava um registro com a **média das amostras da janela**.
5. Grava os CSVs localmente e envia os arquivos de cada registro, por requisição HTTP, para a **Lambda**, que salva no S3.

> O script **não** acessa o S3 diretamente. Quem grava no bucket é a Lambda, então não são necessárias credenciais da AWS na máquina que roda a extração.

### Pipeline de dados na AWS

```
Script_Extracao.py ──POST──► montech-ingest ──► S3 01-bronze/
                                                   │ (evento ObjectCreated)
                                                   ▼
                                         montech-bronze2silver ──► S3 02-silver/
                                                                      │ (evento ObjectCreated)
                                                                      ▼
                                                            montech-silver2gold ──► S3 03-gold/
```

| Função Lambda | Entrada | Saída | Layer (pandas, numpy, pytz) |
|---|---|---|---|
| `montech-ingest` | Requisição HTTP (Function URL) | `01-bronze/` | Não |
| `montech-bronze2silver` | Evento do S3 em `01-bronze/` | `02-silver/` | Sim |
| `montech-silver2gold` | Evento do S3 em `02-silver/` | `03-gold/` | Sim |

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

Bibliotecas usadas pelo `Script_Extracao.py`:

| Biblioteca | Para que serve |
|---|---|
| `pandas` | Monta e grava os CSVs |
| `psutil` | Coleta as métricas do servidor |
| `mysql-connector-python` | Conexão com o MySQL |
| `python-dotenv` | Lê o arquivo `.env` |

O envio à Lambda usa apenas a biblioteca padrão do Python (`urllib`), sem instalar nada extra.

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

O `Script_Extracao.py` lê a variável `URL_LAMBDA` do `.env` (caso não esteja definida, usa a URL padrão configurada no topo do script):

```python
URL_LAMBDA = os.getenv("URL_LAMBDA", "https://<id-da-funcao>.lambda-url.us-east-1.on.aws/")
```

Cole a URL sem espaços no início ou no fim. Enquanto `URL_LAMBDA` estiver vazia ou apontando para uma Lambda inexistente, os envios falham com aviso e os CSVs continuam salvos localmente.

### Como a Lambda recebe os arquivos

- Requisição **POST** na Function URL, com o corpo em `text/csv`.
- O caminho do arquivo no S3 vai no query param `filename`, por exemplo:
  `?filename=01-bronze/<empresa>/<aeroporto>/<token>/<DD-MM-AAAA>/<HH>/<token>-AAAA-MM-DD-HH-MM-SS.csv`
- A Lambda grava o corpo no bucket com essa chave e responde `200`.
- Limite de **6 MB** por requisição. Os arquivos enviados são pequenos (um registro por arquivo).
- Recomendado: validar o `filename` na Lambda (aceitar só chaves começando com `01-bronze/` e sem `..`).

---

## Configuração na AWS (Lambdas, Layer e S3)

Região utilizada em todo o projeto: **us-east-1 (N. Virgínia)**.
Nos nomes abaixo, substitua `SEU_BUCKET` pelo nome do bucket do projeto (exemplo: `montech-datalake-4333`).

Pacote de código: todas as funções usam o mesmo arquivo `functions_lambda.zip`, que contém `lambda_ingest.py`, `lambda_bronze2silver.py`, `lambda_silver2gold.py`, `etl_bronze2silver.py` e `etl_silver2gold.py`.

### Resumo das 3 funções

| Configuração | `montech-ingest` | `montech-bronze2silver` | `montech-silver2gold` |
|---|---|---|---|
| Runtime | Python 3.14 | Python 3.14 | Python 3.14 |
| Arquitetura | x86_64 | x86_64 | x86_64 |
| Handler | `lambda_ingest.lambda_handler` | `lambda_bronze2silver.lambda_handler` | `lambda_silver2gold.lambda_handler` |
| Memória | 256 MB | 1024 MB | 1024 MB |
| Timeout | 30 segundos | 120 segundos | 120 segundos |
| Layer | Nenhuma (Camadas: 0) | `montech-python-dependencies` (Camadas: 1) | `montech-python-dependencies` (Camadas: 1) |
| Gatilho | Nenhum (usa Function URL) | S3, prefixo `01-bronze/` | S3, prefixo `02-silver/` |
| Function URL | Sim | Não | Não |
| Simultaneidade reservada | Não | Não | 1 |

### Passo 1. Criar a Lambda de ingestão (`montech-ingest`)

Recebe os CSVs enviados pelo `Script_Extracao.py` e grava no S3, na pasta `01-bronze/`.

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

A Function URL é o endereço que o `Script_Extracao.py` usa para enviar os arquivos.

**Caminho:** Console AWS → **Lambda** → **Funções** → `montech-ingest` → aba **Configuração** → **URL da função** → **Criar URL da função**

1. **Tipo de autenticação:** `NONE`.
2. Clique em **Salvar**.
3. Copie a URL gerada, no formato `https://<id>.lambda-url.us-east-1.on.aws/`. Ela também aparece em **Visão geral da função** → **URL da função**.
4. Cole a URL na variável `URL_LAMBDA` do `.env` do coletor (veja a seção [Configuração do MySQL e da URL da Lambda](#configuração-do-mysql-e-da-url-da-lambda)).

> Com autenticação `NONE`, o endpoint fica acessível publicamente. O coletor atual não assina requisições AWS. Para produção, adicione um mecanismo de autenticação compatível com o coletor.

### Passo 3. Construir a Layer Python (pandas, numpy e pytz)

A Layer fornece as bibliotecas usadas pelas Lambdas de processamento. Ela é gerada com Docker para ficar compatível com o ambiente Linux da Lambda.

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

Lê os arquivos novos de `01-bronze/`, trata os dados e grava o resultado em `02-silver/`.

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

> O código usa `pandas`, `pytz` e o módulo `etl_bronze2silver.py`. Por isso esta função também precisa da Layer.

### Passo 5. Criar a Lambda Silver → Gold (`montech-silver2gold`)

Lê os arquivos novos de `02-silver/`, consolida os dados e grava o resultado em `03-gold/`.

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
Isso faz a função processar um arquivo por vez, evitando duas execuções atualizando os arquivos históricos ao mesmo tempo.

### Passo 6. Configurar os eventos do S3

Os eventos ligam o bucket às Lambdas: quando um arquivo novo é criado em uma pasta, a Lambda correspondente é executada.

**Caminho:** Console AWS → **S3** → bucket `SEU_BUCKET` → aba **Propriedades** → **Notificações de eventos** → **Criar notificação de evento**

Crie as duas notificações abaixo.

**Notificação 1: Bronze → Silver**

| Campo | Valor |
|---|---|
| Nome do evento | `bronze-to-silver` |
| Prefixo | `01-bronze/` |
| Sufixo | Deixe em branco |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-bronze2silver` |

**Notificação 2: Silver → Gold**

| Campo | Valor |
|---|---|
| Nome do evento | `silver-to-gold` |
| Prefixo | `02-silver/` |
| Sufixo | Deixe em branco |
| Tipos de evento | **Todos os eventos de criação de objetos** (`s3:ObjectCreated:*`) |
| Destino | **Função do Lambda** → `montech-silver2gold` |

> Não use filtro de sufixo `.csv`: o Java também envia JSONs de chamados ao Bronze, e as funções diferenciam os arquivos pelo caminho e pela extensão.

### Passo 7. Conferir a configuração

| O que conferir | Onde olhar |
|---|---|
| As 3 funções existem | Console AWS → **Lambda** → **Funções** |
| `montech-ingest` tem URL | **Visão geral da função** → **URL da função** (e **Camadas (0)**) |
| `montech-bronze2silver` tem gatilho S3 e Layer | **Visão geral da função** (bloco **S3** e **Camadas (1)**) e aba **Configuração** → **Gatilhos** |
| `montech-silver2gold` tem gatilho S3 e Layer | **Visão geral da função** (bloco **S3** e **Camadas (1)**) e aba **Configuração** → **Gatilhos** |
| Os arquivos do código estão na função | Aba **Código** → explorador de arquivos: `etl_bronze2silver.py`, `etl_silver2gold.py`, `lambda_bronze2silver.py`, `lambda_ingest.py` e `lambda_silver2gold.py` |
| Os eventos do S3 existem | **S3** → bucket → **Propriedades** → **Notificações de eventos** |

Ainda não é necessário ter dados históricos no bucket: eles são gerados quando o coletor começa a enviar arquivos.

---

## Organização dos arquivos

O `Organizador.py` devolve a pasta do servidor. A partir dela, o script cria:

```
<pasta do Organizador>/<token>/<DD-MM-AAAA>/
├── <token>-AAAA-MM-DD.csv                              CSV do dia (somente local)
├── <token>-AAAA-MM-DD-processos.csv                    processos do dia (somente local)
└── <HH>/
    ├── <token>-AAAA-MM-DD-HH-MM-SS.csv                 um registro de componentes
    └── <token>-AAAA-MM-DD-HH-MM-SS-processos.csv       um registro de processos
```

- O CSV do dia é o histórico local, com todas as linhas, e **não** é enviado.
- Os arquivos da pasta da hora são pequenos, enviados **uma única vez** cada.
- No S3, a chave começa sempre com `01-bronze/` e segue o mesmo caminho acima.
- Se um envio falhar, o arquivo fica pendente e é reenviado nos próximos registros (e ao encerrar com `Ctrl+C`).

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

---

## Execução local da ETL (sem AWS; MySQL somente para referência)

O projeto possui um executor local que simula o Data Lake usando pastas do próprio computador. Ele reutiliza as transformações de Bronze -> Silver e Silver -> Gold, sem acessar S3 ou Lambdas. Para simular os chamados, consulta somente os dados de servidores, aeroportos e componentes ativos no MySQL; não consulta Jira nem grava dados no banco.

### Estrutura esperada

Coloque os arquivos de captura na pasta Bronze, mantendo a hierarquia criada pelo coletor:

```text
bronze/
└── <empresa>/
    └── <id-aeroporto>/
        └── <token-servidor>/
            └── <DD-MM-AAAA>/
                └── <HH>/
                    ├── <token>-...-components.csv
                    └── <token>-...-processos.csv
```

As pastas `silver/` e `gold/` serão criadas automaticamente. O executor não move nem apaga arquivos da Bronze.

### Instalação

Com Python 3.9 ou superior, na raiz do repositório:

```bash
python -m venv .venv
```

Windows (PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Linux:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Executar o fluxo completo

Windows, Linux ou macOS:

```bash
python etl_local.py
```

O comando executa Bronze -> Silver, Silver -> Gold, simula localmente os chamados a partir do histórico de `java-alertas` e trata os JSONs gerados por Bronze -> Silver -> Gold, em uma única execução.

### Gerar histórico sintético

O gerador grava por padrão diretamente em `bronze/` na raiz do projeto. Por exemplo:

```powershell
python gerar_historico.py --days 1 --end-date 2026-12-01
```

Isso gera os arquivos da data informada dentro da Bronze existente. Arquivos com o mesmo caminho e nome serão sobrescritos ao gerar novamente o mesmo período.

Os episódios acima dos limites são esparsos: cada métrica alertável tem 25% de chance por dia e não recebe episódios em dias consecutivos. Com 3 servidores e 5 métricas alertáveis por servidor, a média esperada é de aproximadamente 12 episódios em 4 dias; o total real varia conforme a semente.

Para executar `todas` ou `silver-gold`, configure no `.env` as credenciais de leitura do MySQL e o caminho onde a ETL deve gerar o CSV local de referência. A consulta junta `servidor`, `aeroporto`, `servidorcomponente` e `componente`, filtra servidores e aeroportos ativos, e exporta as colunas:

`token`, `idServidor`, `nomeServidor`, `idAeroporto`, `nomeAeroporto`, `codigoAeroporto`, `idEmpresa`, `idServidorComponente`, `nomeComponente`, `nomeCodigo`, `unidadeMedida`, `limiteAtencao`, `limiteCritico`.

Exemplo de `.env`:

```env
DB_HOST=localhost
DB_USER=usuario_leitura
DB_PASSWORD=senha
DB_NAME=montech
DB_PORT=3306
CSV_REFERENCIA_CHAMADOS=referencia_chamados.csv
MINUTOS_PARA_ALERTAR=5
TOLERANCIA_REGISTROS_MS=90000
FUSO_HORARIO=America/Sao_Paulo
SEMENTE_FECHAMENTO=0
BASE_LINK_JIRA=https://jira-simulado.local
```

Em cada execução de `todas` ou `silver-gold` que tenha componentes para processar, a ETL atualiza `CSV_REFERENCIA_CHAMADOS` com os dados do MySQL e usa esse arquivo na simulação. O caminho relativo é resolvido a partir da pasta do projeto. Cada chamado histórico gera eventos ABERTO e FECHADO, com duração determinística entre 2 e 5 horas. A duração tem distribuição concentrada perto de 3,5 horas, recebe um ajuste pela severidade e aumenta para inícios fora do horário comercial ou em fins de semana. Esses prazos são dados sintéticos, não tempos reais de resolução.

Executar somente uma etapa:

```bash
python etl_local.py --etapa bronze-silver
python etl_local.py --etapa silver-gold
```

`bronze-silver` não acessa o MySQL; `silver-gold` precisa das variáveis `DB_*`, pois atualiza a referência antes da simulação de chamados.

Também é possível informar diretórios diferentes:

```bash
python etl_local.py --bronze ./bronze --silver ./silver --gold ./gold
```

### Saídas geradas

- `silver/<empresa>/<aeroporto>/<token>/...`: CSV de componentes tratados e JSON de processos.
- `gold/series/<empresa>/<aeroporto>/<token>/<data>.json`: séries temporais diárias; após gravar os artefatos do servidor, mantém somente as últimas 7 datas disponíveis.
- `gold/diagnostico/<empresa>/<aeroporto>/<token>.json`: agregações e estatísticas por resolução.
- `gold/atual/<empresa>/<aeroporto>/<token>.json`: snapshot mais recente.
- `gold/java-alertas/<token>.json`: snapshot mais recente de métricas, mantendo o contrato atual.
- `gold/java-alertas-historico/<token>/<data-local>/<ate>.json`: um snapshot por minuto para consumo histórico pelo Java; mantém 90 dias de datas disponíveis.
- `gold/processos/<empresa>/<aeroporto>/<token>.json`: processos mais recentes, quando disponíveis.
- `referencia_chamados.csv`: dados atuais de servidores e componentes ativos exportados do MySQL para a simulação.
- `bronze/01-bronze/<empresa>/<aeroporto>/chamados/<token>/<dd-MM-yyyy>/<chaveJira>-<EVENTO>.json`: eventos ABERTO e FECHADO gerados pelo simulador local.
- `silver/<empresa>/<aeroporto>/chamados/<token>/...`: eventos validados e normalizados pela etapa local Bronze -> Silver.
- `gold/chamados/<empresa>/<aeroporto>/<token>/<chaveJira>.json`: registro consolidado, atualizado pela lógica existente de chamados Gold.

O simulador Python lê `java-alertas-historico`, aplica localmente a regra de sustentação configurada em `MINUTOS_PARA_ALERTAR` (5 registros por padrão) e gera os eventos JSON de chamados descritos acima. O tratamento dos eventos reutiliza as etapas locais existentes de Bronze -> Silver -> Gold, incluindo o cálculo de reincidência. O histórico de métricas não é alterado por essa simulação.

A saída é JSON, não CSV; este fluxo local não chama Jira nem gera o CSV de importação do Jira. Antes de cada execução, somente as pastas de saída `chamados/<token>` correspondentes aos tokens do CSV de referência são substituídas.

Para executar os testes focados:

```bash
python -m pytest tests/test_simular_java_local.py tests/test_etl_chamados_local.py tests/test_etl_local_calls.py tests/test_etl_local_history.py
```

### Observações

- A execução de `bronze-silver` não precisa do `.env`; `todas` e `silver-gold` precisam das configurações `DB_*` e não precisam que o CSV de referência já exista.
- A ETL local não precisa de credenciais AWS e não acessa Jira. A consulta MySQL é somente leitura e usada para gerar a referência local.
- Para gerar Bronze usando o coletor `Script_Extracao.py`, o coletor continua precisando do MySQL para autenticar o usuário e localizar o servidor. A execução local da ETL começa a partir dos CSVs já existentes na Bronze.
- A execução AWS existente não foi substituída: `etl_1.py` e as funções Lambda continuam disponíveis.
- Para testar com segurança, use uma cópia dos CSVs reais em `bronze/`. A ETL não altera os originais.
