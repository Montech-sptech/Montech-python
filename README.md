# Montech-backend

Este repositório tem como fim a organização do backend do projeto, onde utilizaremos Java e Python.

---

## Visão geral da extração

O `Script_Extracao.py` monitora um servidor 24/7. O fluxo é:

1. Conecta ao banco MySQL.
2. Faz o login do usuário (email e senha).
3. Pede o **token do servidor** e busca no banco os componentes selecionados para ele.
4. Em loop, amostra as métricas (CPU, RAM, disco, rede, temperatura, processos...) e grava um registro com a **média das amostras da janela**.
5. Grava os CSVs localmente e envia os arquivos de cada registro, por requisição HTTP, para a **Lambda**, que salva no S3.

> O script **não** acessa o S3 diretamente. Quem grava no bucket é a Lambda, então não são necessárias credenciais da AWS na máquina que roda a extração.

---

## Pré-requisitos

- Python 3.9 ou superior
- Banco MySQL acessível, com as tabelas `usuario`, `servidor`, `componente` e `servidorcomponente`
- Arquivo `.env` com as credenciais do banco (veja abaixo)
- URL da função Lambda configurada no script (veja abaixo)
- Os arquivos `Script_Extracao.py` e `Organizador.py` **na mesma pasta**
- Windows: terminal executado como **Administrador** (necessário para ler a temperatura da CPU)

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

## Configuração do MySQL

Crie um arquivo `.env` na raiz do projeto, copie e cole o template abaixo e preencha com as suas credenciais:

```env
DB_HOST=localhost
DB_USER=UserBanco
DB_PASSWORD=SenhaUser
DB_NAME=NomeDataBase
```

---

## Configuração da Lambda (envio ao S3)

No topo do `Script_Extracao.py`, preencha a constante com a **Function URL** da Lambda:

```python
URL_LAMBDA = "https://<id-da-funcao>.lambda-url.us-east-1.on.aws/"
```

- Substitua `<id-da-funcao>` pela URL real da sua função (aba **Configuração → URL da função** no console da AWS).
- A URL fica entre aspas, **sem espaços** no início ou no fim. O script remove espaços sobrando, mas vale conferir.
- Enquanto `URL_LAMBDA` estiver vazia, os envios falham com um aviso e os CSVs continuam salvos localmente.

### Como a Lambda recebe os arquivos

- Requisição **POST** na Function URL, com o corpo em `text/csv`.
- O caminho do arquivo no S3 vai no query param `filename`, por exemplo:
  `?filename=01-bronze/<empresa>/<aeroporto>/<token>/<DD-MM-AAAA>/<HH>/<token>-AAAA-MM-DD-HH-MM-SS.csv`
- A Lambda grava o corpo no bucket com essa chave e responde `200`.

### Requisitos da função na AWS

- Role da Lambda com a permissão `s3:PutObject` no bucket do projeto.
- Function URL criada e com o tipo de autenticação definido (recomendado: não deixar aberta ao público sem proteção).
- Limite de **6 MB** por requisição. Os arquivos enviados são pequenos (um registro por arquivo), então não chegam perto disso.
- Recomendado: validar o `filename` na Lambda (aceitar só chaves começando com `01-bronze/` e sem `..`).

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
| Resposta HTTP 403 | Function URL com autenticação ou permissão que bloqueia a requisição |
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

Para a primeira execução de `todas` ou `silver-gold`, configure no `.env` as credenciais de leitura do MySQL e o caminho onde a ETL deve gerar o CSV local de referência. A consulta junta `servidor`, `aeroporto`, `servidorcomponente` e `componente`, filtra servidores e aeroportos ativos, e exporta as colunas:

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

Em execuções de `todas` ou `silver-gold` que tenham componentes para processar, a ETL reutiliza o CSV válido em `CSV_REFERENCIA_CHAMADOS` sem consultar o MySQL. Se o arquivo não existir ou estiver inválido, tenta gerá-lo pelo banco. Para buscar limites e componentes atualizados, use `--atualizar-referencia`; se o MySQL estiver indisponível, a ETL avisa e reutiliza um CSV local válido. O caminho relativo é resolvido a partir da pasta do projeto. Cada chamado histórico gera eventos ABERTO e FECHADO, com duração determinística entre 2 e 5 horas. A duração tem distribuição concentrada perto de 3,5 horas, recebe um ajuste pela severidade e aumenta para inícios fora do horário comercial ou em fins de semana. Esses prazos são dados sintéticos, não tempos reais de resolução.

Atualizar manualmente a referência pelo MySQL (se não houver dados Silver para processar, informe `--etapa silver-gold`):

```powershell
python etl_local.py --etapa silver-gold --atualizar-referencia
```

Executar somente uma etapa:

```bash
python etl_local.py --etapa bronze-silver
python etl_local.py --etapa silver-gold
```

`bronze-silver` não acessa o MySQL. `silver-gold` usa o CSV de referência local se válido; as variáveis `DB_*` só são necessárias quando a referência precisa ser criada ou quando se solicita uma atualização.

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
