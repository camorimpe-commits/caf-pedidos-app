# FarmaHub | Gestão CAF

Automação de análise de pedidos da CAF (Streamlit).

## Estrutura do repositório
```
app.py
requirements.txt
.gitignore
.streamlit/config.toml
.streamlit/secrets.toml.example   <- modelo; o secrets.toml real NÃO vai para o GitHub
```

## Publicar (GitHub + Streamlit Community Cloud)
1. Crie um repositório **privado** no GitHub e envie estes arquivos (mantenha a estrutura de pastas).
2. Em share.streamlit.io: **New app** → escolha o repositório, branch `main`, arquivo `app.py`.
3. Em **Advanced settings → Secrets**, cole o conteúdo de `.streamlit/secrets.toml.example`
   já com as senhas reais e as credenciais do Google.
4. Planilha de auditoria: crie uma aba chamada **acessos**, com cabeçalho
   `data_hora | identificador | nome | registro | evento | detalhes`, e compartilhe a
   planilha (Editor) com o `client_email` da conta de serviço.
5. Deploy. Se algo falhar, veja **Manage app → Logs**.

## Eventos gravados na auditoria
LOGIN_OK, LOGIN_FALHA, LOGIN_BLOQUEADO, LOGOUT, PROCESSAMENTO, ERRO_PROCESSAMENTO,
ERRO_PDF_VAZIO, ERRO_PDF_SAIDA, DOWNLOAD_EXCEL, DOWNLOAD_PDF.

## Teste rápido após o deploy
1. Login com um usuário válido; confira se aparece uma linha LOGIN_OK na planilha.
2. Processe um pedido que você já conhece (de preferência com PDF) e compare com o resultado antigo.
3. Troque um arquivo sem clicar em Processar: o aviso de "resultado desatualizado" deve aparecer e os downloads ficam bloqueados.
