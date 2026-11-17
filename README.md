# 📦 FarmaHub | Gestão CAF

**Automação da análise de pedidos de medicamentos de uma Central de Abastecimento Farmacêutica (CAF), com separação por lote (FEFO), leitura de requisições em PDF e trilha de auditoria.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-app-FF4B4B?logo=streamlit&logoColor=white)
![pandas](https://img.shields.io/badge/pandas-data-150458?logo=pandas&logoColor=white)
![Google Sheets](https://img.shields.io/badge/Google%20Sheets-auditoria-34A853?logo=googlesheets&logoColor=white)

---

## Sobre o projeto

Em uma CAF, cada pedido de reposição das unidades de saúde precisa ser conferido contra o consumo da unidade, o estoque que ela já possui e o que existe disponível no estoque central, respeitando validade e embalagem. Feito manualmente, esse processo é lento e sujeito a erro.

O **FarmaHub** automatiza esse fluxo. O farmacêutico envia três arquivos, clica em **Processar** e recebe a análise pronta: o que enviar, quanto, de quais lotes, e um documento para registro no sistema oficial.

| Entrada | Conteúdo |
|---|---|
| **Estoque da CAF** (CSV/Excel) | Lotes, validades, saldos e fator de embalagem |
| **Planilhas de pedido** (CSV/Excel) | Consumo médio mensal (CM) e estoque de cada unidade, por categoria |
| **Requisições** (PDF) | Itens e quantidades efetivamente solicitados pela unidade |

| Saída | Conteúdo |
|---|---|
| **Relatório Excel** | Uma aba por categoria, uma aba consolidada e a aba `Separacao_FEFO`, já formatadas |
| **PDF de atendimento** | Documento para registro no HORUS / CAF, por categoria ou consolidado |
| **Auditoria** | Cada login, processamento, erro e download registrado em Google Sheets |

<!--
  DEMONSTRAÇÃO: adicione capturas de tela SEM dados reais (ver seção "Privacidade") e descomente:

  ![Tela principal](docs/img/tela-principal.png)
  ![Resultado por categoria](docs/img/resultado.png)
-->

## Fluxo de processamento

```mermaid
flowchart LR
    A["Estoque CAF<br/>(CSV/Excel)"] --> D
    B["Planilhas de pedido<br/>por categoria"] --> D
    C["Requisições PDF"] --> E["Leitura e validação<br/>do PDF"]
    E --> D["Motor de regras<br/>cobertura, dias-alvo,<br/>fator de embalagem"]
    D --> F["Separação FEFO<br/>por lote"]
    F --> G["Relatório Excel"]
    F --> H["PDF de atendimento<br/>(HORUS / CAF)"]
    D -.-> I[("Auditoria<br/>Google Sheets")]
```

## Principais funcionalidades

### Motor de regras
- **Cobertura em dias** a partir do consumo médio e do estoque da unidade, com parâmetros ajustáveis na barra lateral (dias-alvo, limite de excesso e validade mínima).
- **Recomendação automática** por item, por exemplo `ENVIAR - PRIORIDADE ALTA` (cobertura abaixo de 15 dias), `ENVIAR COMPLEMENTO PARA N DIAS`, `ENVIAR - DEMANDA NÃO ATENDIDA`, `NÃO ENVIAR - ESTOQUE PARADO` e `BLOQUEAR ENVIO - ESTOQUE ACIMA DO NECESSÁRIO`.
- **Ajuste por fator de embalagem**: a quantidade respeita múltiplos da embalagem sem ultrapassar o saldo disponível.
- **Classificação de atendimento da CAF**: `ATENDER`, `ATENDER PARCIAL` ou `NÃO ATENDER`, conforme o estoque central.

### Separação FEFO (First Expire, First Out)
- Seleciona os lotes pelo vencimento mais próximo, respeitando a validade mínima configurada.
- O saldo é **consumido em ordem de prioridade entre categorias** (Saúde Mental → MMH → Medicamento), para que uma categoria não leve estoque já reservado para outra.
- Paletes bloqueados operacionalmente ficam fora da separação (lista configurável).

### Leitura de requisições em PDF
- Extração por posição das colunas com `pdfplumber`, tolerando nomes de produto quebrados em mais de uma linha.
- **O cruzamento com o PDF acontece antes do FEFO.** Assim, itens não requisitados não consomem estoque da CAF e a aba de separação bate com a quantidade autorizada.
- Itens do PDF que não puderam ser lidos são **listados na tela**, em vez de sumirem silenciosamente do relatório.
- **Trava de segurança**: se um PDF é enviado mas nenhum item é lido, o processamento é interrompido para não gerar um relatório com itens que ninguém pediu. Um diagnóstico é exibido para facilitar o suporte.
- Painel de **calibração das colunas** para administradores, para lidar com mudanças de layout do documento.

### Controle de consumo de papel
- Conta as **páginas de cada PDF de requisição** enviado e grava na aba `consumo_papel`, uma linha por arquivo (data, usuário, unidade, arquivo, páginas e hash).
- O hash do conteúdo evita contar duas vezes o mesmo documento reprocessado.
- O total de páginas também aparece na linha `PROCESSAMENTO` do log de auditoria.

### Segurança e auditoria
- Login por registro profissional, com senhas guardadas nos *Secrets* (nunca no repositório) e comparação em tempo constante.
- **Bloqueio por tentativas**: 5 falhas em 10 minutos bloqueiam o acesso.
- Trilha de auditoria em Google Sheets. Falha na gravação do log **nunca derruba o aplicativo**.
- Aviso de **resultado desatualizado**: se qualquer arquivo ou parâmetro mudar depois do processamento, os downloads ficam bloqueados até um novo processamento.

## Stack

| Camada | Tecnologia |
|---|---|
| Interface e hospedagem | Streamlit / Streamlit Community Cloud |
| Dados | pandas, NumPy |
| Leitura de PDF | pdfplumber |
| Geração de documentos | xlsxwriter (Excel), ReportLab (PDF) |
| Auditoria | gspread + Google Service Account |
| Observabilidade (opcional) | Microsoft Clarity |

## Estrutura do repositório

```
app.py                           # aplicação completa
requirements.txt
.gitignore
.streamlit/config.toml
.streamlit/secrets.toml.example  # modelo; o secrets.toml real NÃO vai para o GitHub
```

## Como executar

### Localmente

```bash
git clone https://github.com/<seu-usuario>/<seu-repositorio>.git
cd <seu-repositorio>

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .streamlit/secrets.toml.example .streamlit/secrets.toml
# edite o secrets.toml com senhas e credenciais de teste

streamlit run app.py
```

### Publicando no Streamlit Community Cloud

1. Crie um repositório **privado** no GitHub e envie os arquivos, mantendo a estrutura de pastas.
2. Em [share.streamlit.io](https://share.streamlit.io), escolha **Novo aplicativo**, o repositório, a branch `main` e o arquivo `app.py`.
3. Em **Configurações avançadas → Segredos**, cole o conteúdo de `.streamlit/secrets.toml.example` já com as senhas reais e as credenciais do Google.
4. Prepare a planilha de auditoria:
   - Crie uma aba chamada `acessos` com o cabeçalho `data_hora | identificador | nome | registro | evento | detalhes`.
   - Compartilhe a planilha (permissão de **Editor**) com o `client_email` da conta de serviço.
   - A aba `consumo_papel` **é criada automaticamente** no primeiro processamento com PDF.
5. Clique em **Implantar**. Se algo falhar, abra **Gerenciar aplicativo → Logs**.

### Configuração dos Secrets

```toml
[usuarios]                 # senha de cada registro (CRF/ADM)
[usuarios_info]            # (opcional) nome e registro de cada usuário
[gcp_service_account]      # credenciais da conta de serviço do Google
[planilha_acessos]         # id = "<ID da planilha de auditoria>"
[clarity]                  # (opcional) ativo = true / id = "<projeto>"
```

## Auditoria

**Eventos registrados na aba `acessos`:**
`LOGIN_OK`, `LOGIN_FALHA`, `LOGIN_BLOQUEADO`, `LOGOUT`, `PROCESSAMENTO`, `ERRO_PROCESSAMENTO`, `ERRO_PDF_VAZIO`, `ERRO_PDF_SAIDA`, `DOWNLOAD_EXCEL`, `DOWNLOAD_PDF`.

**Colunas da aba `consumo_papel`:**
`data_hora | identificador | nome | registro | unidade | arquivo_pdf | paginas | hash_arquivo`

## Teste rápido após o deploy

1. Faça login com um usuário válido e confira se aparece uma linha `LOGIN_OK` na planilha.
2. Processe um pedido que você já conhece (de preferência com PDF) e compare com o resultado antigo. Confira também a linha `PROCESSAMENTO` (com o total de páginas) e a nova linha na aba `consumo_papel`.
3. Troque um arquivo sem clicar em **Processar**: o aviso de "resultado desatualizado" deve aparecer e os downloads ficam bloqueados.

## Privacidade e dados

O sistema trabalha com dados de **estoque, consumo e requisições por unidade**, e não com dados de pacientes. Os arquivos enviados são processados em memória durante a sessão. O que persiste é apenas a trilha de auditoria (quem fez o quê, e quando) e o registro de páginas consumidas.

> **Ao compartilhar capturas de tela ou exemplos publicamente**, use dados fictícios ou anonimizados.

## Roadmap

- [ ] Plano B para PDFs escaneados ou de layout diferente (OCR / modelo com visão), com validação humana
- [ ] Alertas de requisições fora do padrão de consumo da unidade
- [ ] Previsão de demanda com sazonalidade, a partir do histórico de processamentos
- [ ] Alocação do estoque entre unidades por prioridade de cobertura
- [ ] Painel de consumo de papel por mês e por unidade
- [ ] Migração do histórico para banco de dados (BigQuery, PostgreSQL ou Supabase)

## Autor

**[Seu Nome]**, [sua formação/cargo]
[LinkedIn](https://www.linkedin.com/in/seu-perfil) · [GitHub](https://github.com/seu-usuario)

## Licença

[Defina aqui: por exemplo, MIT, ou "Todos os direitos reservados" caso o código pertença à instituição.]
