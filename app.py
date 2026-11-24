# -*- coding: utf-8 -*-
"""
FarmaHub | Gestão CAF - Automação de análise de pedidos.

Versão consolidada. As REGRAS DE NEGÓCIO (cobertura, dias-alvo, fator de
embalagem, FEFO, status de atendimento) permanecem as mesmas do app original.
O que mudou: robustez, auditoria, leitura do PDF e organização do fluxo.

Secrets esperados (Streamlit Cloud -> Settings -> Secrets):
  [usuarios]               senha de cada CRF/ADM
  [usuarios_info]          (opcional) nome/registro de cada CRF/ADM
  [gcp_service_account]    credenciais da conta de serviço do Google
  [planilha_acessos]       id = "<ID da planilha>"  (aba chamada "acessos")
  [clarity]                (opcional) ativo = true / id = "<projeto>"
Veja .streamlit/secrets.toml.example
"""
import hashlib
import hmac
import io
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

import numpy as np
import pandas as pd
import pdfplumber
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

try:  # o log de acessos é opcional: sem as libs o app continua funcionando
    import gspread
    from google.oauth2.service_account import Credentials

    GSPREAD_DISPONIVEL = True
except Exception:  # pragma: no cover
    GSPREAD_DISPONIVEL = False

logger = logging.getLogger("farmahub")

# ============================================================
# CONFIGURAÇÕES DA PÁGINA (precisa ser o primeiro comando st.*)
# ============================================================
st.set_page_config(
    page_title="Automação CAF - Análise de Pedidos",
    page_icon="📦",
    layout="wide",
)

# ============================================================
# PARÂMETROS E CONSTANTES
# ============================================================
FUSO_BRASIL = timezone(timedelta(hours=-3))
ESCOPOS_GOOGLE = ["https://www.googleapis.com/auth/spreadsheets"]

CATEGORIAS_KEYWORDS = {
    "Saude_Mental": ["saude mental", "saude_mental", "saudemental"],
    "MMH": ["mmh"],
    "Medicamento": [
        "medicamento",
        "medicamentos",
        "compramedicamento",
        "compramedicamentos",
    ],
}
ORDEM_PROCESSAMENTO = ["Saude_Mental", "MMH", "Medicamento"]
DIAS_MES = 30

# Paletes que não podem ser usados na separação (regra operacional da CAF)
PALETES_EXCLUIDOS = [2026, 9071, 9072, 9075, 1592, 1498, 4040]

# Posições (x) padrão das colunas no PDF da requisição
X_PROGRAMA_PADRAO, X_QTD_PADRAO = 350, 490

# Proteção do login
MAX_TENTATIVAS_LOGIN = 5
JANELA_BLOQUEIO_S = 600  # 10 minutos

# Usuários de contingência. O ideal é cadastrar [usuarios_info] nos Secrets
# e REMOVER estes nomes do código (principalmente se o repositório for público).
USUARIOS_PADRAO = {
    "16805": {"nome": "Gabrielle Moura", "registro": "CRF: 16805"},
    "4159": {"nome": "Cláudia Galvão", "registro": "CRF: 4159"},
    "9559": {"nome": "Andreza Ferreira", "registro": "CRF: 9559"},
    "180681": {"nome": "Cristiano Amorim", "registro": "ADM: 180681"},
}

# ============================================================
# ESTILO E DESIGN DE FUNDO
# ============================================================
url_imagem_fundo = "https://images.unsplash.com/photo-1576091160399-112ba8d25d1d?q=80&w=1920&auto=format&fit=crop"
st.markdown(
    f"""
    <style>
    .stApp {{
        background-color: #f0f4f8;
        background-image:
            linear-gradient(rgba(240, 244, 248, 0.80), rgba(240, 244, 248, 0.80)),
            url("{url_imagem_fundo}");
        background-size: cover;
        background-position: center;
        background-repeat: no-repeat;
        background-attachment: fixed;
    }}

    section[data-testid="stSidebar"] {{
        background-color: rgba(255, 255, 255, 0.93) !important;
        backdrop-filter: blur(10px);
    }}

    .stTextInput > div > div > input {{
        background-color: #ffffff !important;
        border-radius: 8px;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================
# TEMPO / DATA (sempre no horário do Brasil, não do servidor)
# ============================================================
def agora_brasil():
    return datetime.now(FUSO_BRASIL)


def hoje_brasil():
    return pd.Timestamp(agora_brasil().date())


# ============================================================
# REGISTRO DE ACESSOS NO GOOGLE SHEETS (AUDITORIA)
# ============================================================
@st.cache_resource(show_spinner=False)
def _conectar_aba_acessos():
    credenciais = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=ESCOPOS_GOOGLE
    )
    cliente = gspread.authorize(credenciais)
    try:
        cliente.set_timeout(10)  # nunca deixa o login pendurado se o Google demorar
    except Exception:
        pass
    planilha = cliente.open_by_key(st.secrets["planilha_acessos"]["id"])
    return planilha.worksheet("acessos")


def registrar_evento(evento, identificador="", nome="", registro="", detalhes=""):
    """Grava uma linha na planilha de acessos. NUNCA derruba o app.

    Tenta 2 vezes (reconectando na segunda). Retorna True/False e guarda o
    estado em session_state['auditoria_ok'] para o ADM visualizar.
    """
    if not GSPREAD_DISPONIVEL:
        st.session_state["auditoria_ok"] = False
        return False

    linha = [
        agora_brasil().strftime("%Y-%m-%d %H:%M:%S"),
        str(identificador)[:30],
        str(nome)[:100],
        str(registro)[:50],
        str(evento)[:50],
        str(detalhes)[:300],
    ]
    for _tentativa in range(2):
        try:
            aba = _conectar_aba_acessos()
            aba.append_row(linha, value_input_option="RAW")
            st.session_state["auditoria_ok"] = True
            return True
        except Exception as e:
            logger.warning("[registrar_evento] falha ao gravar no Sheets: %s", e)
            try:
                _conectar_aba_acessos.clear()  # força reconexão
            except Exception:
                pass
    st.session_state["auditoria_ok"] = False
    return False


def _dados_sessao():
    return dict(
        identificador=st.session_state.get("logged_in_id", ""),
        nome=st.session_state.get("logged_in_user", ""),
        registro=st.session_state.get("logged_in_registro", ""),
    )


def registrar_evento_sessao(evento, detalhes=""):
    return registrar_evento(evento, detalhes=detalhes, **_dados_sessao())


# ============================================================
# CONSUMO DE PAPEL (páginas das requisições em PDF)
# ============================================================
ABA_PAPEL = "consumo_papel"
CABECALHO_PAPEL = [
    "data_hora", "identificador", "nome", "registro",
    "unidade", "arquivo_pdf", "paginas", "hash_arquivo",
]
COL_HASH_PAPEL = CABECALHO_PAPEL.index("hash_arquivo") + 1  # coluna (1-based) usada na deduplicação


@st.cache_resource(show_spinner=False)
def _conectar_aba_papel():
    """Abre a aba 'consumo_papel' (e a cria com cabeçalho se ainda não existir)."""
    credenciais = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=ESCOPOS_GOOGLE
    )
    cliente = gspread.authorize(credenciais)
    try:
        cliente.set_timeout(10)
    except Exception:
        pass
    planilha = cliente.open_by_key(st.secrets["planilha_acessos"]["id"])
    try:
        return planilha.worksheet(ABA_PAPEL)
    except gspread.WorksheetNotFound:
        aba = planilha.add_worksheet(title=ABA_PAPEL, rows=2000, cols=len(CABECALHO_PAPEL))
        aba.append_row(CABECALHO_PAPEL, value_input_option="RAW")
        return aba


def contar_paginas_pdfs(files_pdf):
    """Conta as páginas de cada PDF enviado.

    Retorna [{arquivo, paginas, hash}]. 'paginas' é None se o PDF não abriu.
    O hash do conteúdo identifica a MESMA requisição: reprocessar o mesmo PDF
    (ex.: depois de corrigir uma planilha) não conta papel duas vezes.
    """
    resultado = []
    for f in files_pdf or []:
        nome = getattr(f, "name", "pdf")
        dados = f.getvalue()
        try:
            with pdfplumber.open(io.BytesIO(dados)) as pdf:
                paginas = len(pdf.pages)
        except Exception as e:
            logger.warning("[contar_paginas_pdfs] não abriu %s: %s", nome, e)
            paginas = None
        resultado.append({
            "arquivo": nome,
            "paginas": paginas,
            "hash": hashlib.sha1(dados).hexdigest()[:16],
        })
    return resultado


def total_paginas(info_pdfs):
    return sum(i["paginas"] or 0 for i in info_pdfs)


def registrar_consumo_papel(info_pdfs, unidade=""):
    """Grava 1 linha por PDF na aba 'consumo_papel' (uma única chamada ao Sheets).

    Ignora PDFs já contabilizados (mesmo hash). NUNCA derruba o app.
    """
    if not GSPREAD_DISPONIVEL or not info_pdfs:
        return False

    vistos = st.session_state.setdefault("_pdfs_contabilizados", set())
    pendentes = [i for i in info_pdfs if i["hash"] not in vistos]
    if not pendentes:
        return True

    d = _dados_sessao()
    agora = agora_brasil().strftime("%Y-%m-%d %H:%M:%S")
    for _tentativa in range(2):
        try:
            aba = _conectar_aba_papel()
            ja_gravados = set(aba.col_values(COL_HASH_PAPEL))  # evita duplicar entre sessões
            novos = [i for i in pendentes if i["hash"] not in ja_gravados]
            if novos:
                aba.append_rows(
                    [
                        [
                            agora, str(d["identificador"])[:30], str(d["nome"])[:100],
                            str(d["registro"])[:50], str(unidade)[:100],
                            str(i["arquivo"])[:100],
                            i["paginas"] if i["paginas"] is not None else "",
                            i["hash"],
                        ]
                        for i in novos
                    ],
                    value_input_option="RAW",
                )
            vistos.update(i["hash"] for i in pendentes)
            return True
        except Exception as e:
            logger.warning("[registrar_consumo_papel] falha ao gravar: %s", e)
            try:
                _conectar_aba_papel.clear()
            except Exception:
                pass
    return False


# ============================================================
# ECONOMIA (itens que deixaram de ser enviados) E TEMPO DE USO
# ============================================================
ABA_ECONOMIA = "economia"
ABA_SESSOES = "sessoes"

CABECALHO_ECONOMIA = (
    "id_analise", "data_hora", "analisado_por", "unidade",
    "codigo_produto", "produto", "tipo_produto",
    "qtd_solicitada", "qtd_recomendada", "qtd_economizada",
)
CABECALHO_SESSOES = (
    "session_id", "identificador", "nome", "registro",
    "inicio", "ultima_interacao", "ultimo_sinal",
    "duracao_tela_min", "tempo_ativo_min", "encerrada_por_logout",
)

INTERVALO_SINAL_SEG = 60      # "sinal de vida" da tela aberta (local, sem rede)
INTERVALO_GRAVACAO_SEG = 120  # a cada quanto tempo o sinal é gravado no Google Sheets
LIMITE_OCIOSO_SEG = 300       # intervalo entre cliques acima disso não conta como uso ativo


def _garantir_cabecalho(aba, cabecalho):
    """Se a aba já existia sem alguma coluna nova (só 1 faltando), insere a coluna na
    posição certa para os dados novos não ficarem desalinhados. Nunca levanta erro."""
    try:
        atual = [str(c).strip() for c in aba.row_values(1)]
        esperado = list(cabecalho)
        faltando = [c for c in esperado if c not in atual]
        if len(faltando) == 1 and len(atual) == len(esperado) - 1:
            pos = esperado.index(faltando[0]) + 1  # 1-based
            aba.insert_cols([[faltando[0]]], col=pos, value_input_option="RAW")
    except Exception as e:
        logger.warning("[garantir_cabecalho] %s: %s", getattr(aba, "title", "?"), e)


@st.cache_resource(show_spinner=False)
def _conectar_aba_generica(nome_aba, cabecalho):
    """Abre a aba `nome_aba` (e a cria com o cabeçalho se ainda não existir)."""
    credenciais = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=ESCOPOS_GOOGLE
    )
    cliente = gspread.authorize(credenciais)
    try:
        cliente.set_timeout(10)
    except Exception:
        pass
    planilha = cliente.open_by_key(st.secrets["planilha_acessos"]["id"])
    try:
        aba = planilha.worksheet(nome_aba)
        _garantir_cabecalho(aba, cabecalho)
        return aba
    except gspread.WorksheetNotFound:
        aba = planilha.add_worksheet(title=nome_aba, rows=2000, cols=len(cabecalho))
        aba.append_row(list(cabecalho), value_input_option="RAW")
        return aba


def _celula(v, casas=None):
    """Converte para algo aceito pelo Sheets (NaN/None viram vazio)."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except Exception:
        pass
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return round(float(v), casas) if casas is not None else float(v)
    return v


# ---------------------------- ECONOMIA ----------------------------
def classificar_tipo_produto(valor):
    """Padroniza a coluna tipo_produto em MEDICAMENTO ou MMH.

    Valor fora desses dois grupos é mantido (em maiúsculas, sem acento), para
    aparecer na planilha em vez de ser classificado errado.
    """
    t = limpar_texto_chave(valor)
    if not t:
        return ""
    if "MMH" in t or "MATERIAL" in t:
        return "MMH"
    if "MEDICAMENTO" in t:
        return "MEDICAMENTO"
    return t


def calcular_economia(resultados_categorias):
    """Itens em que o sistema recomendou MENOS do que a unidade pediu no PDF.

    qtd_economizada = qtd_solicitada_pdf - qtd_recomendada_envio   (só se > 0)
    Ex.: pedido de 1.000 e recomendação de 400 -> economia de 600.
    A falta de estoque na CAF NÃO entra aqui (a recomendação é anterior a ela).
    """
    if not resultados_categorias:
        return pd.DataFrame()
    d = pd.concat(resultados_categorias.values(), ignore_index=True)
    sol = pd.to_numeric(d.get("qtd_solicitada_pdf", 0), errors="coerce").fillna(0)
    rec = pd.to_numeric(d.get("qtd_recomendada_envio", 0), errors="coerce").fillna(0)
    d["qtd_solicitada"] = sol
    d["qtd_recomendada"] = rec
    d["qtd_economizada"] = (sol - rec).clip(lower=0)
    return d[d["qtd_economizada"] > 0]


def registrar_economia(resultados_categorias, unidade, assinatura):
    """Grava 1 linha por item com economia na aba 'economia' (uma única chamada).

    Mesmas entradas no mesmo dia não são contadas duas vezes. NUNCA derruba o app.
    """
    if not GSPREAD_DISPONIVEL or not resultados_categorias:
        return False
    try:
        itens = calcular_economia(resultados_categorias)
        if itens.empty:
            return True
        agora = agora_brasil()
        id_analise = hashlib.sha1(
            (repr(assinatura) + agora.strftime("%Y-%m-%d")).encode("utf-8")
        ).hexdigest()[:12]
        if st.session_state.get("_economia_gravada") == id_analise:
            return True

        aba = _conectar_aba_generica(ABA_ECONOMIA, CABECALHO_ECONOMIA)
        if id_analise in set(aba.col_values(1)):  # já gravada (outra sessão)
            st.session_state["_economia_gravada"] = id_analise
            return True

        d_data = agora.strftime("%Y-%m-%d %H:%M:%S")
        quem = str(_dados_sessao()["nome"])[:100]
        linhas = [
            [
                id_analise, d_data, quem, str(unidade)[:100],
                str(r.get("codigo_produto", ""))[:30], str(r.get("produto", ""))[:120],
                classificar_tipo_produto(r.get("tipo_produto", "")),
                _celula(r["qtd_solicitada"]), _celula(r["qtd_recomendada"]),
                _celula(r["qtd_economizada"]),
            ]
            for r in itens.to_dict("records")
        ]
        aba.append_rows(linhas, value_input_option="RAW")
        st.session_state["_economia_gravada"] = id_analise
        return True
    except Exception as e:
        logger.warning("[registrar_economia] falha ao gravar: %s", e)
        try:
            _conectar_aba_generica.clear()
        except Exception:
            pass
        return False


# ------------------------- TEMPO DE USO -------------------------
def _fmt_dt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _min(seg):
    return round(max(0.0, seg) / 60.0, 1)


def _gravar_sessao_uso(final=False):
    """Cria (1ª vez) ou atualiza a linha da sessão na aba 'sessoes'. Nunca levanta erro."""
    if not GSPREAD_DISPONIVEL or "_uso_id" not in st.session_state:
        return False
    ss = st.session_state
    try:
        d = _dados_sessao()
        inicio, sinal, inter = ss["_uso_inicio"], ss["_uso_sinal"], ss["_uso_inter"]
        linha = [
            ss["_uso_id"], str(d["identificador"])[:30], str(d["nome"])[:100],
            str(d["registro"])[:50], _fmt_dt(inicio), _fmt_dt(inter), _fmt_dt(sinal),
            _min((sinal - inicio).total_seconds()), _min(ss.get("_uso_ativo_seg", 0.0)),
            "SIM" if final else "NÃO",
        ]
        aba = _conectar_aba_generica(ABA_SESSOES, CABECALHO_SESSOES)
        if "_uso_linha" not in ss:
            resp = aba.append_row(linha, value_input_option="RAW")
            m = re.search(r"!A(\d+)", str(resp.get("updates", {}).get("updatedRange", "")))
            ss["_uso_linha"] = int(m.group(1)) if m else aba.find(ss["_uso_id"]).row
        else:
            n = ss["_uso_linha"]
            aba.update(
                range_name=f"A{n}:{chr(64 + len(linha))}{n}",
                values=[linha],
                value_input_option="RAW",
            )
        ss["_uso_gravado_em"] = agora_brasil()
        return True
    except Exception as e:
        logger.warning("[sessao_uso] falha ao gravar: %s", e)
        try:
            _conectar_aba_generica.clear()
        except Exception:
            pass
        return False


def marcar_interacao_uso():
    """Chamar a CADA execução completa do script (clique, upload, etc.)."""
    import uuid

    ss, agora = st.session_state, agora_brasil()
    if "_uso_id" not in ss:
        ss["_uso_id"] = uuid.uuid4().hex[:12]
        ss["_uso_inicio"] = ss["_uso_inter"] = ss["_uso_sinal"] = agora
        ss["_uso_ativo_seg"] = 0.0
        _gravar_sessao_uso()  # cria a linha já no 1º acesso
        return
    intervalo = (agora - ss["_uso_inter"]).total_seconds()
    ss["_uso_ativo_seg"] += min(intervalo, LIMITE_OCIOSO_SEG)
    ss["_uso_inter"] = ss["_uso_sinal"] = agora


def _sinal_de_vida():
    """Roda sozinho a cada INTERVALO_SINAL_SEG enquanto a aba do navegador estiver aberta."""
    ss = st.session_state
    if "_uso_id" not in ss:
        return
    agora = agora_brasil()
    ss["_uso_sinal"] = agora
    if (agora - ss.get("_uso_gravado_em", ss["_uso_inicio"])).total_seconds() >= INTERVALO_GRAVACAO_SEG:
        _gravar_sessao_uso()


if hasattr(st, "fragment"):
    _sinal_de_vida = st.fragment(run_every=INTERVALO_SINAL_SEG)(_sinal_de_vida)


def encerrar_sessao_uso():
    """Chamar no clique em 'Sair', ANTES de st.session_state.clear()."""
    if "_uso_id" in st.session_state:
        st.session_state["_uso_sinal"] = agora_brasil()
        _gravar_sessao_uso(final=True)


# ---------------- ENCERRAMENTO AUTOMÁTICO APÓS O DOWNLOAD DO EXCEL ----------------
ENCERRAR_SESSAO_APOS_EXCEL = True   # False = desliga o recurso (volta ao comportamento anterior)
SEGUNDOS_ATE_ENCERRAR = 120          # folga para o download terminar (e para baixar o PDF, se precisar)


def _ao_baixar_excel(unidade):
    """Callback do botão de download do Excel: registra o evento e agenda o encerramento."""
    registrar_evento_sessao("DOWNLOAD_EXCEL", f"{unidade}")
    if ENCERRAR_SESSAO_APOS_EXCEL:
        st.session_state["_encerrar_em"] = agora_brasil() + timedelta(seconds=SEGUNDOS_ATE_ENCERRAR)


def _encerramento_automatico():
    """Mostra a contagem regressiva e, ao zerar, reexecuta o app para encerrar a sessão."""
    alvo = st.session_state.get("_encerrar_em")
    if not alvo:
        return
    restante = (alvo - agora_brasil()).total_seconds()
    if restante <= 0:
        st.rerun()
    st.info(
        f"✅ Download concluído. Esta sessão será encerrada em {int(restante) + 1} s. "
        "Se precisar do PDF, baixe agora."
    )


if hasattr(st, "fragment"):
    _encerramento_automatico = st.fragment(run_every=3)(_encerramento_automatico)


def aplicar_encerramento_automatico():
    """Se o prazo do encerramento chegou: fecha a sessão de uso, registra LOGOUT e volta ao login."""
    alvo = st.session_state.get("_encerrar_em")
    if not alvo or agora_brasil() < alvo:
        return
    encerrar_sessao_uso()
    registrar_evento_sessao("LOGOUT", "Automático após download do Excel")
    st.session_state.clear()
    st.session_state["_aviso_login"] = (
        "✅ Download concluído. Por segurança, a sessão foi encerrada. "
        "Faça login novamente para uma nova análise."
    )
    st.rerun()


# ============================================================
# AUTENTICAÇÃO INDIVIDUAL
# ============================================================
def obter_usuarios():
    """Prefere [usuarios_info] dos Secrets; senão usa o dicionário de contingência."""
    try:
        info = st.secrets.get("usuarios_info", None)
        if info:
            return {
                str(k): {"nome": str(v["nome"]), "registro": str(v["registro"])}
                for k, v in dict(info).items()
            }
    except Exception:
        pass
    return USUARIOS_PADRAO


@st.cache_resource(show_spinner=False)
def _controle_tentativas():
    """Dicionário compartilhado entre sessões: identificador -> instantes das falhas."""
    return {}


def _falhas_recentes(identificador):
    store = _controle_tentativas()
    agora = time.time()
    recentes = [t for t in store.get(identificador, []) if agora - t < JANELA_BLOQUEIO_S]
    if recentes:
        store[identificador] = recentes
    else:
        store.pop(identificador, None)
    return recentes


def _registrar_falha(identificador):
    store = _controle_tentativas()
    if identificador in store or len(store) < 1000:
        store.setdefault(identificador, []).append(time.time())


def password_entered():
    if st.session_state.get("password_correct"):
        return  # idempotente: evita processar o login duas vezes

    identificador = str(st.session_state.get("login_usuario", "")).strip()[:30]
    senha = str(st.session_state.get("login_senha", ""))
    st.session_state["login_msg"] = None

    try:
        senhas = st.secrets["usuarios"]
    except Exception:
        st.session_state["password_correct"] = False
        return

    if len(_falhas_recentes(identificador)) >= MAX_TENTATIVAS_LOGIN:
        st.session_state["password_correct"] = False
        st.session_state["login_msg"] = (
            "🔒 Muitas tentativas incorretas. Aguarde alguns minutos e tente novamente."
        )
        return

    usuarios = obter_usuarios()
    dados_usuario = usuarios.get(identificador)
    senha_correta = None
    if dados_usuario is not None:
        try:
            senha_correta = str(senhas[identificador])
        except Exception:
            senha_correta = None

    if dados_usuario is None or senha_correta is None:
        st.session_state["password_correct"] = False
        if identificador and senha:
            _registrar_falha(identificador)
            registrar_evento(
                "LOGIN_FALHA",
                identificador=identificador,
                detalhes="CRF/ADM não cadastrado",
            )
        return

    if hmac.compare_digest(senha.encode("utf-8"), senha_correta.encode("utf-8")):
        st.session_state["password_correct"] = True
        st.session_state["logged_in_user"] = dados_usuario["nome"]
        st.session_state["logged_in_registro"] = dados_usuario["registro"]
        st.session_state["logged_in_id"] = identificador
        _controle_tentativas().pop(identificador, None)
        try:
            st.session_state.pop("login_senha", None)
        except Exception:
            pass
        registrar_evento(
            "LOGIN_OK",
            identificador=identificador,
            nome=dados_usuario["nome"],
            registro=dados_usuario["registro"],
        )
    else:
        st.session_state["password_correct"] = False
        if senha:  # evita registrar tentativa com senha vazia
            _registrar_falha(identificador)
            registrar_evento(
                "LOGIN_FALHA",
                identificador=identificador,
                nome=dados_usuario["nome"],
                registro=dados_usuario["registro"],
                detalhes="Senha incorreta",
            )
            if len(_falhas_recentes(identificador)) >= MAX_TENTATIVAS_LOGIN:
                registrar_evento(
                    "LOGIN_BLOQUEADO",
                    identificador=identificador,
                    nome=dados_usuario["nome"],
                    registro=dados_usuario["registro"],
                    detalhes=f"{MAX_TENTATIVAS_LOGIN} falhas em {JANELA_BLOQUEIO_S // 60} min",
                )


def check_password():
    try:
        _senhas_cadastradas = st.secrets["usuarios"]  # atribuição: NUNCA deixar solta (o Streamlit exibiria na tela)
        if not _senhas_cadastradas:
            raise KeyError("usuarios")
    except Exception:
        st.error(
            "⚠️ As senhas individuais não foram configuradas no Streamlit Secrets."
        )
        st.info(
            "Em Settings → Secrets, crie a seção [usuarios] e cadastre uma senha para cada CRF/ADM."
        )
        return False

    if st.session_state.get("password_correct", False):
        return True

    st.markdown("<br><br>", unsafe_allow_html=True)
    st.markdown(
        "<h1 style='text-align: center; color: #1e293b;'>💊 FarmaHub | Gestão CAF</h1>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<p style='text-align: center; color: #64748b;'>Automação de Pedidos e Controle Inteligente</p>",
        unsafe_allow_html=True,
    )

    _c1, col2, _c3 = st.columns([1, 1.5, 1])
    with col2:
        aviso_login = st.session_state.pop("_aviso_login", None)
        if aviso_login:
            st.info(aviso_login)
        with st.form("form_login"):
            st.text_input("CRF / ADM", key="login_usuario")
            st.text_input("Senha", type="password", key="login_senha")
            enviado = st.form_submit_button(
                "Entrar", width="stretch", type="primary"
            )
        if enviado:
            password_entered()
            if st.session_state.get("password_correct"):
                st.rerun()
        if st.session_state.get("password_correct") is False:
            st.error(
                st.session_state.get("login_msg")
                or "😕 CRF/ADM ou senha incorretos."
            )
    return False


if not check_password():
    st.stop()


# ============================================================
# RASTREAMENTO - MICROSOFT CLARITY (opcional, desligado por padrão)
# ============================================================
def injetar_clarity():
    """Só roda se [clarity] ativo = true nos Secrets. Falha nunca derruba o app."""
    try:
        cfg = st.secrets.get("clarity", None)
        if not cfg or not cfg.get("ativo", False):
            return
        projeto = str(cfg.get("id", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9]{6,20}", projeto):
            return
        codigo = f"""
        <script>
        (function() {{
            var d = window.parent.document;
            if (!d.getElementById('clarity-script')) {{
                var s = d.createElement('script');
                s.id = 'clarity-script'; s.type = 'text/javascript'; s.async = true;
                s.src = "https://www.clarity.ms/tag/{projeto}";
                d.head.appendChild(s);
            }}
        }})();
        </script>
        """
        if hasattr(st, "iframe"):
            st.iframe(codigo.strip(), height=1)
        else:  # versões antigas do Streamlit
            import streamlit.components.v1 as components

            components.html(codigo, height=0, width=0)
    except Exception as e:
        logger.info("Clarity indisponível: %s", e)


injetar_clarity()

# ============================================================
# TERMOS DE USO E SEGURANÇA
# ============================================================
st.sidebar.title("🔒 Segurança & Termos")
with st.sidebar.expander("Termos de Uso e LGPD"):
    st.markdown(
        """
        **Uso Restrito:** Sistema exclusivo para profissionais autorizados da CAF.

        **Privacidade (LGPD):** Esta aplicação não coleta dados pessoais de pacientes.

        **Responsabilidade:** A validação técnica final cabe ao farmacêutico responsável.
        """
    )

aceite = st.sidebar.checkbox("Declaro que li e concordo com os termos.")
if not aceite:
    st.warning(
        "⚠️ Por favor, confirme o aceite dos Termos de Uso na barra lateral para prosseguir."
    )
    st.stop()


# ============================================================
# EXTRAÇÃO DO PDF MANTENDO A ORDEM ORIGINAL
# ============================================================
def agrupar_linhas(words, tol=3.0):
    """Agrupa palavras na mesma linha visual (tolerância em pontos no eixo Y)."""
    linhas, atual, ref = [], [], None
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if ref is None or w["top"] - ref <= tol:
            if ref is None:
                ref = w["top"]
            atual.append(w)
        else:
            linhas.append(sorted(atual, key=lambda x: x["x0"]))
            atual, ref = [w], w["top"]
    if atual:
        linhas.append(sorted(atual, key=lambda x: x["x0"]))
    return linhas


def parse_qtd(txt):
    """'1.000' -> 1000 | '1.000,00' -> 1000 | '10 UN' -> 10 | 'abc' -> None."""
    m = re.search(r"\d[\d.]*(?:,\d+)?", str(txt or ""))
    if not m:
        return None
    try:
        valor = float(m.group(0).replace(".", "").replace(",", "."))
    except ValueError:
        return None
    return int(np.ceil(valor))


def _linha_ignorada(texto_linha):
    return (
        "Justificativa:" in texto_linha
        or "Página" in texto_linha
        or ("Produto" in texto_linha and "Programa" in texto_linha)
    )


def diagnostico_pdf(files_pdf, max_linhas=12):
    """Mostra o que o pdfplumber enxerga (texto + posição X de cada palavra).
    Serve para calibrar as colunas quando a leitura do PDF retorna 0 itens."""
    saida = []
    for file_pdf in files_pdf:
        try:
            file_pdf.seek(0)
            with pdfplumber.open(file_pdf) as pdf:
                total_palavras = 0
                amostra = []
                for pagina in pdf.pages:
                    words = pagina.extract_words()
                    total_palavras += len(words)
                    if words and not amostra:
                        for linha in agrupar_linhas(words)[:max_linhas]:
                            amostra.append(
                                " | ".join(f"{w['text']}@{int(w['x0'])}" for w in linha)
                            )
                saida.append(
                    f"ARQUIVO: {file_pdf.name} — {len(pdf.pages)} página(s), "
                    f"{total_palavras} palavra(s) com texto"
                    + ("  ⚠️ SEM TEXTO (PDF escaneado/imagem?)" if total_palavras == 0 else "")
                )
                saida.extend(amostra)
        except Exception as e:
            saida.append(f"ARQUIVO: {getattr(file_pdf, 'name', '?')} — erro ao abrir: {e}")
        finally:
            try:
                file_pdf.seek(0)
            except Exception:
                pass
    return "\n".join(saida)


MAX_LINHAS_CONTINUACAO = 2  # linhas extras toleradas quando o nome do produto quebra


def _registrar_item_pdf(item, txt_qtd, dados, problemas, ordem):
    qtd = parse_qtd(txt_qtd)
    if qtd is None:
        problemas.append({
            "arquivo": item["arquivo"], "pagina": item["pagina"],
            "codigo_produto": item["codigo"], "produto_pdf": item["nome"],
            "motivo": f"Quantidade ilegível: '{txt_qtd}'",
        })
        return ordem
    dados.append({
        "ordem_pdf": ordem,
        "codigo_produto": item["codigo"],
        "produto_pdf": item["nome"],
        "PROGRAMA DE SAÚDE": item["prog"],
        "qtd_solicitada_pdf": qtd,
    })
    return ordem + 1


def extrair_dados_pdf_multiplos(files_pdf, x_programa=X_PROGRAMA_PADRAO, x_qtd=X_QTD_PADRAO):
    """Lê as requisições em PDF. Retorna (df_itens, df_problemas).

    df_problemas lista tudo que foi visto mas NÃO pôde ser lido com segurança
    (quantidade ilegível, código sem quantidade), para nada sumir em silêncio.
    """
    dados, problemas = [], []
    ordem_global = 0

    for file_pdf in files_pdf:
        file_pdf.seek(0)
        nome_arq = getattr(file_pdf, "name", "pdf")
        with pdfplumber.open(file_pdf) as pdf:
            for num_pag, pagina in enumerate(pdf.pages, start=1):
                pendente, linhas_pend = None, 0

                for linha_words in agrupar_linhas(pagina.extract_words()):
                    texto_linha = " ".join(w["text"] for w in linha_words)
                    if _linha_ignorada(texto_linha):
                        continue

                    col_produto, col_programa, col_quantidade = [], [], []
                    for w in linha_words:
                        x = w["x0"]
                        if x < x_programa:
                            col_produto.append(w["text"])
                        elif x_programa <= x < x_qtd:
                            col_programa.append(w["text"])
                        else:
                            col_quantidade.append(w["text"])

                    txt_prod = " ".join(col_produto).strip()
                    txt_prog = " ".join(col_programa).strip()
                    txt_qtd = " ".join(col_quantidade).strip()

                    match_cod = re.match(r"^(\d+)\s*[-*]*\s*(.*)", txt_prod)
                    if match_cod:
                        if pendente is not None:
                            problemas.append({
                                "arquivo": pendente["arquivo"], "pagina": pendente["pagina"],
                                "codigo_produto": pendente["codigo"],
                                "produto_pdf": pendente["nome"],
                                "motivo": "Código sem quantidade na linha",
                            })
                            pendente = None
                        item = {
                            "codigo": match_cod.group(1),
                            "nome": match_cod.group(2).strip(),
                            "prog": txt_prog,
                            "arquivo": nome_arq,
                            "pagina": num_pag,
                        }
                        if txt_qtd:
                            ordem_global = _registrar_item_pdf(
                                item, txt_qtd, dados, problemas, ordem_global
                            )
                        else:
                            pendente, linhas_pend = item, 0
                    elif pendente is not None:
                        # nome do produto quebrou em mais de uma linha
                        linhas_pend += 1
                        if txt_prog and not pendente["prog"]:
                            pendente["prog"] = txt_prog
                        if txt_qtd:
                            ordem_global = _registrar_item_pdf(
                                pendente, txt_qtd, dados, problemas, ordem_global
                            )
                            pendente = None
                        else:
                            if txt_prod:
                                pendente["nome"] = f"{pendente['nome']} {txt_prod}".strip()
                            if linhas_pend >= MAX_LINHAS_CONTINUACAO:
                                problemas.append({
                                    "arquivo": pendente["arquivo"], "pagina": pendente["pagina"],
                                    "codigo_produto": pendente["codigo"],
                                    "produto_pdf": pendente["nome"],
                                    "motivo": "Código sem quantidade na linha",
                                })
                                pendente = None

                if pendente is not None:
                    problemas.append({
                        "arquivo": pendente["arquivo"], "pagina": pendente["pagina"],
                        "codigo_produto": pendente["codigo"],
                        "produto_pdf": pendente["nome"],
                        "motivo": "Código sem quantidade na linha",
                    })

    df_problemas = pd.DataFrame(
        problemas,
        columns=["arquivo", "pagina", "codigo_produto", "produto_pdf", "motivo"],
    )
    if not dados:
        return pd.DataFrame(), df_problemas

    df_pdf_concat = pd.DataFrame(dados)
    df_pdf = df_pdf_concat.groupby("codigo_produto", as_index=False).agg({
        "ordem_pdf": "min",
        "produto_pdf": "first",
        "PROGRAMA DE SAÚDE": "first",
        "qtd_solicitada_pdf": "sum",
    })
    return df_pdf, df_problemas


@st.cache_data(show_spinner=False, max_entries=8, ttl=3600)
def extrair_pdfs_cacheado(arquivos, x_programa, x_qtd):
    """Lê os PDFs uma vez por conteúdo: reprocessar os mesmos PDFs fica instantâneo."""
    objs = []
    for nome, dados in arquivos:
        b = io.BytesIO(dados)
        b.name = nome
        objs.append(b)
    return extrair_dados_pdf_multiplos(objs, x_programa, x_qtd)


# ============================================================
# GERADOR DE PDF DA RECOMENDAÇÃO
# ============================================================
def _int_seguro(valor):
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return 0


def _txt_pdf(valor):
    """Texto seguro para o reportlab (que interpreta o conteúdo como XML)."""
    if valor is None or (not isinstance(valor, str) and pd.isna(valor)):
        return ""
    return escape(str(valor))


def gerar_pdf_atendimento(
    df_resultado, nome_unidade, num_requisicao, usuario_analista, titulo_cat=""
):
    buffer = io.BytesIO()

    if "ordem_pdf" in df_resultado.columns:
        df_resultado = df_resultado.sort_values("ordem_pdf", na_position="last")

    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=15,
        leftMargin=15,
        topMargin=15,
        bottomMargin=15,
    )

    elements = []
    styles = getSampleStyleSheet()

    estilo_titulo = ParagraphStyle(
        "TituloPDF",
        parent=styles["Heading2"],
        fontSize=13,
        leading=15,
        textColor=colors.HexColor("#1e3a8a"),
        spaceAfter=4,
    )
    estilo_info = ParagraphStyle(
        "InfoPDF",
        parent=styles["Normal"],
        fontSize=9,
        leading=11,
        textColor=colors.HexColor("#374151"),
        spaceAfter=8,
    )
    estilo_celula = ParagraphStyle(
        "CelulaPDF", parent=styles["Normal"], fontSize=7.5, leading=9.5
    )

    titulo_doc = (
        f"<b>RELATÓRIO DE RECOMENDAÇÃO DE ATENDIMENTO - CAF ({_txt_pdf(titulo_cat)})</b>"
        if titulo_cat
        else "<b>RELATÓRIO DE RECOMENDAÇÃO DE ATENDIMENTO - CAF</b>"
    )
    elements.append(Paragraph(titulo_doc, estilo_titulo))

    info_texto = (
        f"<b>Unidade:</b> {_txt_pdf(nome_unidade)} | "
        f"<b>Req N°:</b> {_txt_pdf(num_requisicao)} | "
        f"<b>Analisado por:</b> {_txt_pdf(usuario_analista)}"
    )
    elements.append(Paragraph(info_texto, estilo_info))

    dados_tabela = [[
        "Cód.",
        "Descrição do Produto",
        "Programa de Saúde",
        "Qtd Aut.",
        "Status Atendimento",
    ]]

    for _, row in df_resultado.iterrows():
        dados_tabela.append([
            str(row.get("codigo_produto", "")),
            Paragraph(_txt_pdf(row.get("produto", "")), estilo_celula),
            Paragraph(_txt_pdf(row.get("PROGRAMA DE SAÚDE", "")), estilo_celula),
            str(_int_seguro(row.get("qtd_autorizada_caf", 0))),
            Paragraph(_txt_pdf(row.get("status_atendimento_caf", "")), estilo_celula),
        ])

    tabela = Table(dados_tabela, colWidths=[45, 310, 175, 50, 220], repeatRows=1)
    tabela.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("ALIGN", (3, 0), (3, -1), "CENTER"),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ])
    )

    elements.append(tabela)
    doc.build(elements)

    buffer.seek(0)
    return buffer


# ============================================================
# FUNÇÕES DE PROCESSAMENTO
# ============================================================
@st.cache_data(show_spinner=False, max_entries=6, ttl=3600)
def _ler_bytes(dados, filename):
    nome = filename.lower()
    if nome.endswith((".xls", ".xlsx")):
        return pd.read_excel(io.BytesIO(dados))

    try:
        dados.decode("utf-8")
        codificacao = "utf-8-sig"
    except UnicodeDecodeError:
        codificacao = "latin-1"
    df = pd.read_csv(io.BytesIO(dados), sep=";", encoding=codificacao)
    if df.shape[1] <= 1:  # talvez o separador seja vírgula
        df_virgula = pd.read_csv(io.BytesIO(dados), sep=",", encoding=codificacao)
        if df_virgula.shape[1] > 1:
            df = df_virgula
    return df


def ler_arquivo_seguro(file_obj):
    nome = getattr(file_obj, "name", "arquivo")
    try:
        df = _ler_bytes(file_obj.getvalue(), nome)
    except ImportError as e:
        st.error(
            f"Faltam dependências para ler {nome} (verifique openpyxl/xlrd no requirements.txt): {e}"
        )
        return None
    except Exception as e:
        st.error(f"Erro ao ler o arquivo {nome}: {e}")
        return None
    if df is None or df.empty:
        st.error(f"O arquivo {nome} está vazio ou sem linhas de dados.")
        return None
    return df


def normalizar_texto(texto):
    texto = unicodedata.normalize("NFKD", str(texto))
    return texto.encode("ascii", "ignore").decode("utf-8").lower()


def compactar_nome(texto):
    return re.sub(r"[^a-z0-9]", "", normalizar_texto(texto))


def padronizar_colunas(df):
    df = df.copy()
    df.columns = (
        df.columns.astype(str)
        .str.strip()
        .str.lower()
        .str.replace(" ", "_", regex=False)
    )
    return df.loc[:, ~df.columns.str.contains("^unnamed", case=False)]


def _texto_br_para_float(valor):
    texto = str(valor).strip()
    if not texto or texto.lower() in {"nan", "none", "nat"}:
        return np.nan
    texto = texto.replace(".", "").replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return np.nan


def _valor_para_float(valor):
    if isinstance(valor, (bool, np.bool_)):
        return np.nan
    if isinstance(valor, (int, float, np.integer, np.floating)):
        return float(valor)
    return _texto_br_para_float(valor)


def numero_br_para_float(serie):
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce").fillna(0).clip(lower=0)
    # coluna mista (números + textos no formato brasileiro): converte item a item
    return (
        pd.to_numeric(serie.map(_valor_para_float), errors="coerce")
        .fillna(0)
        .clip(lower=0)
    )


def limpar_texto_chave(valor):
    if pd.isna(valor):
        return ""
    valor = str(valor).strip().upper()
    valor = unicodedata.normalize("NFKD", valor)
    valor = valor.encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", valor)


def _mapear_unicos(serie, func):
    """Aplica func só aos valores únicos (o estoque tem poucos produtos e muitas linhas)."""
    unicos = serie.drop_duplicates()
    mapa = dict(zip(unicos, unicos.apply(func)))
    return serie.map(mapa)


def limpar_codigo_produto(valor):
    if pd.isna(valor):
        return ""
    valor = str(valor).strip()
    valor = re.sub(r"\.0$", "", valor)
    return re.sub(r"\D", "", valor)


def encontrar_coluna_programa(df):
    candidatos = [
        "programa_de_saude",
        "programa_saude",
        "programa",
        "programa_de_saude_nome",
    ]
    for coluna in candidatos:
        if coluna in df.columns:
            return coluna
    for coluna in df.columns:
        if limpar_texto_chave(coluna).replace(" ", "_") in {
            "PROGRAMA_DE_SAUDE",
            "PROGRAMA_SAUDE",
            "PROGRAMA",
        }:
            return coluna
    return None


# ------------------------------------------------------------
# REGRAS DE NEGÓCIO (inalteradas)
# ------------------------------------------------------------
def calcular_recomendacao_e_qtd(row, DIAS_ALVO, LIMITE_EXCESSO_DIAS):
    cm = row["cm"]
    estoque = row["estoque"]
    demanda = row.get("demanda_nao_atendida", 0)
    cobertura_dias = row["cobertura_dias"]
    necessidade_bruta = row["necessidade_bruta"]

    if cobertura_dias > LIMITE_EXCESSO_DIAS:
        return 0, "BLOQUEAR ENVIO - ESTOQUE ACIMA DO NECESSÁRIO"
    if cm == 0 and estoque > 0 and demanda == 0:
        return 0, "NÃO ENVIAR - ESTOQUE PARADO"

    if cm == 0 and estoque == 0 and demanda == 0:
        # Quantidade 1 apenas para forçar a consulta ao estoque da CAF.
        # Com requisição em PDF, a quantidade passa a ser a solicitada no PDF.
        return 1, "ENVIAR - ATENDIMENTO POR ESTOQUE LOGÍSTICO"

    qtd_recomendada = int(np.ceil(np.maximum(0, necessidade_bruta)))
    if cm == 0 and estoque == 0 and demanda > 0:
        return qtd_recomendada, "ENVIAR - DEMANDA NÃO ATENDIDA"
    if qtd_recomendada <= 0:
        return 0, "NÃO ENVIAR - COBERTURA SUFICIENTE"
    if cobertura_dias < 15:
        return qtd_recomendada, "ENVIAR - PRIORIDADE ALTA"
    if cobertura_dias < DIAS_ALVO:
        return qtd_recomendada, f"ENVIAR COMPLEMENTO PARA {DIAS_ALVO} DIAS"

    return 0, "ANALISAR"


def _floor_seguro(valor):
    try:
        v = float(valor or 0)
    except (TypeError, ValueError):
        return 0
    if np.isnan(v):
        return 0
    return max(0, int(np.floor(v)))


def ajustar_qtd_por_fator_embalagem(qtd, fator, estoque_disponivel):
    qtd = _floor_seguro(qtd)
    estoque_disponivel = _floor_seguro(estoque_disponivel)
    try:
        fator = int(round(float(fator)))
    except Exception:
        fator = 1
    if fator <= 0:
        fator = 1
    if qtd <= 0 or estoque_disponivel <= 0:
        return 0

    qtd_base = min(qtd, estoque_disponivel)
    qtd_arredondada = int(np.ceil(qtd_base / fator) * fator)

    if qtd_arredondada > estoque_disponivel:
        qtd_arredondada = int(np.floor(estoque_disponivel / fator) * fator)

    return max(0, qtd_arredondada)


def classificar_atendimento_caf(row):
    qtd_recomendada = row["qtd_recomendada_envio"]
    estoque_caf = row["estoque_caf_total"]
    qtd_autorizada = row["qtd_autorizada_caf"]

    if qtd_recomendada <= 0:
        return "NÃO CONSULTAR CAF - SEM NECESSIDADE DE ENVIO"
    if estoque_caf <= 0:
        return "NÃO ATENDER - SEM ESTOQUE DISPONÍVEL NA CAF"
    if qtd_autorizada < qtd_recomendada:
        return "ATENDER PARCIAL - ESTOQUE CAF INSUFICIENTE"

    return "ATENDER - ESTOQUE CAF DISPONÍVEL"


# ------------------------------------------------------------
# CRUZAMENTO COM A REQUISIÇÃO EM PDF
# ------------------------------------------------------------
def aplicar_requisicao_pdf(df_base, df_pdf):
    """Cruza a análise com a requisição em PDF ANTES da separação FEFO.

    - mantém só os itens solicitados no PDF (qtd > 0);
    - regra especial (CM == 0 e ESTOQUE == 0): a quantidade recomendada passa
      a ser a quantidade solicitada no PDF;
    - o programa de saúde do PDF tem prioridade quando estiver preenchido.
    Fazer isso antes do FEFO garante que (a) itens não requisitados não
    consomem estoque da CAF e (b) a aba Separacao_FEFO bate com a quantidade
    autorizada.
    """
    df_base = df_base.copy()
    df_base["codigo_limpo"] = df_base["codigo_produto"].apply(limpar_codigo_produto)

    pdf = df_pdf.copy()
    pdf["codigo_limpo"] = pdf["codigo_produto"].apply(limpar_codigo_produto)
    if "PROGRAMA DE SAÚDE" in pdf.columns:
        pdf["PROGRAMA DE SAÚDE"] = (
            pdf["PROGRAMA DE SAÚDE"].astype(str).str.strip().replace("", np.nan)
        )
    agg = {"qtd_solicitada_pdf": "sum", "ordem_pdf": "min"}
    if "PROGRAMA DE SAÚDE" in pdf.columns:
        agg["PROGRAMA DE SAÚDE"] = "first"
    pdf = pdf.groupby("codigo_limpo", as_index=False).agg(agg)

    df_base = df_base.merge(pdf, on="codigo_limpo", how="left", suffixes=("", "_pdf"))
    df_base["qtd_solicitada_pdf"] = df_base["qtd_solicitada_pdf"].fillna(0).astype(int)

    if "PROGRAMA DE SAÚDE_pdf" in df_base.columns:
        df_base["PROGRAMA DE SAÚDE"] = df_base["PROGRAMA DE SAÚDE_pdf"].combine_first(
            df_base["PROGRAMA DE SAÚDE"]
        )
        df_base = df_base.drop(columns=["PROGRAMA DE SAÚDE_pdf"])

    # REGRA ESPECIAL: CM == 0 E ESTOQUE == 0
    mask_sem_historico = (df_base["cm"] == 0) & (df_base["estoque"] == 0)
    df_base.loc[mask_sem_historico, "qtd_recomendada_envio"] = df_base.loc[
        mask_sem_historico, "qtd_solicitada_pdf"
    ]
    df_base.loc[
        mask_sem_historico, "recomendacao_unidade"
    ] = "ENVIAR - ATENDIMENTO POR ESTOQUE LOGÍSTICO"

    df_base = df_base.drop(columns=["codigo_limpo"])
    df_base = df_base[df_base["qtd_solicitada_pdf"] > 0].copy()
    return df_base.sort_values("ordem_pdf", na_position="last")


#### PROCESSAR CATEGORIA ##############


def processar_categoria(
    df_pedido,
    df_estoque_caf_disponivel,
    hoje,
    DIAS_ALVO,
    LIMITE_EXCESSO_DIAS,
    usuario_analisador,
    df_pdf=None,
):
    df = padronizar_colunas(df_pedido)
    colunas_pedido = ["unidade", "tipo_produto", "produto", "cm", "estoque"]
    faltantes = [col for col in colunas_pedido if col not in df.columns]

    if faltantes:
        st.error(f"A planilha está sem as colunas obrigatórias: {faltantes}")
        return None, None, df_estoque_caf_disponivel

    usar_pdf = df_pdf is not None and not df_pdf.empty
    if usar_pdf and "codigo_produto" not in df.columns:
        st.error(
            "A planilha de pedido não tem a coluna 'codigo_produto', necessária para "
            "cruzar com a requisição em PDF. Categoria não processada."
        )
        return None, None, df_estoque_caf_disponivel

    if "demanda_nao_atendida" not in df.columns:
        df["demanda_nao_atendida"] = 0

    coluna_programa = encontrar_coluna_programa(df)
    df["PROGRAMA DE SAÚDE"] = (
        df[coluna_programa]
        .fillna("")
        .astype(str)
        .str.strip()
        .replace("", "Não informado")
        if coluna_programa
        else "Não informado"
    )

    df["cm"] = numero_br_para_float(df["cm"])
    df["estoque"] = numero_br_para_float(df["estoque"])
    df["demanda_nao_atendida"] = numero_br_para_float(df["demanda_nao_atendida"])

    chaves_agrupamento = ["unidade", "tipo_produto", "produto"]
    if "codigo_produto" in df.columns:
        chaves_agrupamento = ["unidade", "tipo_produto", "codigo_produto", "produto"]

    df_base = df.groupby(chaves_agrupamento, as_index=False, dropna=False).agg(
        cm=("cm", "max"),
        estoque=("estoque", "sum"),
        demanda_nao_atendida=("demanda_nao_atendida", "sum"),
        **{"PROGRAMA DE SAÚDE": ("PROGRAMA DE SAÚDE", "first")},
    )

    if df_base.empty:
        st.warning("A planilha de pedido não tem linhas para analisar.")
        return None, None, df_estoque_caf_disponivel

    fator_alvo = DIAS_ALVO / DIAS_MES
    df_base["estoque_alvo"] = df_base["cm"] * fator_alvo
    df_base["necessidade_bruta"] = (
        df_base["estoque_alvo"] + df_base["demanda_nao_atendida"] - df_base["estoque"]
    )
    df_base["cobertura_dias"] = np.where(
        df_base["cm"] > 0, (df_base["estoque"] / df_base["cm"]) * DIAS_MES, 0
    )

    df_base[["qtd_recomendada_envio", "recomendacao_unidade"]] = df_base.apply(
        lambda r: calcular_recomendacao_e_qtd(r, DIAS_ALVO, LIMITE_EXCESSO_DIAS),
        axis=1,
        result_type="expand",
    )

    # Requisição em PDF: só os itens solicitados seguem para a CAF/FEFO
    if usar_pdf:
        df_base = aplicar_requisicao_pdf(df_base, df_pdf)
        if df_base.empty:
            return df_base, pd.DataFrame(), df_estoque_caf_disponivel

    df_base["tipo_produto_chave"] = df_base["tipo_produto"].apply(limpar_texto_chave)
    if "tipo_produto_chave" not in df_estoque_caf_disponivel.columns:
        df_estoque_caf_disponivel["tipo_produto_chave"] = _mapear_unicos(
            df_estoque_caf_disponivel["tipo_produto"], limpar_texto_chave
        )

    if (
        "codigo_produto" in df_base.columns
        and "codigo_produto" in df_estoque_caf_disponivel.columns
    ):
        df_base["codigo_produto_chave"] = df_base["codigo_produto"].apply(
            limpar_codigo_produto
        )
        mask_base = df_base["codigo_produto_chave"] == ""
        df_base.loc[mask_base, "codigo_produto_chave"] = df_base.loc[
            mask_base, "produto"
        ].apply(limpar_texto_chave)
        if "codigo_produto_chave" not in df_estoque_caf_disponivel.columns:
            df_estoque_caf_disponivel["codigo_produto_chave"] = _mapear_unicos(
                df_estoque_caf_disponivel["codigo_produto"], limpar_codigo_produto
            )
            mask_caf = df_estoque_caf_disponivel["codigo_produto_chave"] == ""
            df_estoque_caf_disponivel.loc[
                mask_caf, "codigo_produto_chave"
            ] = df_estoque_caf_disponivel.loc[mask_caf, "produto"].apply(
                limpar_texto_chave
            )
        chaves_merge = ["tipo_produto_chave", "codigo_produto_chave"]
    else:
        df_base["produto_chave"] = df_base["produto"].apply(limpar_texto_chave)
        if "produto_chave" not in df_estoque_caf_disponivel.columns:
            df_estoque_caf_disponivel["produto_chave"] = _mapear_unicos(
                df_estoque_caf_disponivel["produto"], limpar_texto_chave
            )
        chaves_merge = ["tipo_produto_chave", "produto_chave"]

    df_estoque_caf_disponivel = df_estoque_caf_disponivel.sort_values(
        chaves_merge + ["validade_dt"]
    )

    # Consumo médio registrado no estoque da CAF
    col_cm_caf = (
        "consumo_medio" if "consumo_medio" in df_estoque_caf_disponivel.columns else "cm"
    )
    if col_cm_caf in df_estoque_caf_disponivel.columns:
        df_estoque_caf_disponivel["consumo_medio_caf"] = numero_br_para_float(
            df_estoque_caf_disponivel[col_cm_caf]
        )
    else:
        df_estoque_caf_disponivel["consumo_medio_caf"] = 0.0

    # Só lotes com saldo entram no total e no "primeiro a vencer"
    # (lotes já zerados por categorias anteriores não podem ser indicados).
    lotes_com_saldo = df_estoque_caf_disponivel[
        df_estoque_caf_disponivel["saldo_lote_caf"] > 0
    ]
    resumo_saldo = lotes_com_saldo.groupby(chaves_merge, as_index=False).agg(
        estoque_caf_total=("saldo_lote_caf", "sum"),
        lote_primeiro_vencer=("lote", "first"),
        validade_primeiro_vencer=("validade_dt", "first"),
        produto_caf=("produto", "first"),
    )
    resumo_cadastro = df_estoque_caf_disponivel.groupby(
        chaves_merge, as_index=False
    ).agg(
        fator_embalagem=("fator_embalagem", "first"),
        consumo_medio_caf=("consumo_medio_caf", "max"),
    )

    df_base = df_base.merge(resumo_saldo, on=chaves_merge, how="left")
    df_base = df_base.merge(resumo_cadastro, on=chaves_merge, how="left")
    df_base["estoque_caf_total"] = df_base["estoque_caf_total"].fillna(0)
    df_base["lote_primeiro_vencer"] = df_base["lote_primeiro_vencer"].fillna(
        "SEM LOTE DISPONÍVEL"
    )
    df_base["fator_embalagem"] = (
        pd.to_numeric(df_base["fator_embalagem"], errors="coerce").fillna(1).clip(lower=1)
    )
    df_base["consumo_medio_caf"] = df_base["consumo_medio_caf"].fillna(0)

    df_base["qtd_autorizada_caf"] = df_base.apply(
        lambda r: ajustar_qtd_por_fator_embalagem(
            r["qtd_recomendada_envio"],
            r["fator_embalagem"],
            r["estoque_caf_total"],
        ),
        axis=1,
    ).astype(int)

    df_base["status_atendimento_caf"] = df_base.apply(classificar_atendimento_caf, axis=1)
    df_base["Pedido analisado por"] = usuario_analisador

    # ---------------- SEPARAÇÃO FEFO ----------------
    linhas_lotes_fefo = []
    grupos_estoque = df_estoque_caf_disponivel.groupby(chaves_merge, sort=False).indices
    for _, item in df_base.iterrows():
        qtd_restante = float(item["qtd_autorizada_caf"])
        if qtd_restante <= 0:
            continue

        posicoes = grupos_estoque.get(tuple(item[c] for c in chaves_merge))
        if posicoes is None:
            continue
        lotes_item = df_estoque_caf_disponivel.iloc[posicoes].sort_values("validade_dt")
        for idx_lote, lote in lotes_item.iterrows():
            if qtd_restante <= 0:
                break

            saldo_lote = float(lote["saldo_lote_caf"])
            qtd_separar = int(np.floor(min(qtd_restante, saldo_lote)))
            if qtd_separar <= 0:
                continue

            validade_lote = lote.get("validade_dt", pd.NaT)
            linhas_lotes_fefo.append({
                "unidade_solicitante": item.get("unidade", ""),
                "tipo_produto": item.get("tipo_produto", ""),
                "codigo_produto": item.get(
                    "codigo_produto", lote.get("codigo_produto", "")
                ),
                "produto": item.get("produto", lote.get("produto", "")),
                "PROGRAMA DE SAÚDE": item.get("PROGRAMA DE SAÚDE", "Não informado"),
                "lote": lote.get("lote", ""),
                "validade": validade_lote,
                "dias_para_vencer": (
                    (validade_lote - hoje).days if pd.notna(validade_lote) else np.nan
                ),
                "saldo_lote_caf": saldo_lote,
                "fator_embalagem": item.get("fator_embalagem", 1),
                "qtd_separar_lote": qtd_separar,
                "qtd_recomendada_envio": item.get("qtd_recomendada_envio", 0),
                "qtd_autorizada_caf": item.get("qtd_autorizada_caf", 0),
                "Pedido analisado por": usuario_analisador,
                "_idx_lote_estoque": idx_lote,
            })
            qtd_restante -= qtd_separar

    df_lotes_fefo = pd.DataFrame(linhas_lotes_fefo)
    if not df_lotes_fefo.empty:
        consumo_por_idx = df_lotes_fefo.groupby("_idx_lote_estoque")[
            "qtd_separar_lote"
        ].sum()
        for idx_lote, qtd_consumida in consumo_por_idx.items():
            novo_saldo = (
                df_estoque_caf_disponivel.loc[idx_lote, "saldo_lote_caf"] - qtd_consumida
            )
            df_estoque_caf_disponivel.loc[idx_lote, "saldo_lote_caf"] = max(
                0.0, novo_saldo
            )

        df_lotes_fefo = df_lotes_fefo.drop(columns=["_idx_lote_estoque"])
        df_lotes_fefo["validade"] = pd.to_datetime(
            df_lotes_fefo["validade"], errors="coerce"
        ).dt.strftime("%d/%m/%Y")

    df_base["validade_primeiro_vencer"] = pd.to_datetime(
        df_base["validade_primeiro_vencer"], errors="coerce"
    ).dt.strftime("%d/%m/%Y")

    # colunas internas não vão para a tela/Excel
    df_base = df_base.drop(columns=["necessidade_bruta"], errors="ignore")
    df_base = df_base.drop(
        columns=[c for c in df_base.columns if str(c).endswith("_chave")],
        errors="ignore",
    )

    # ---------------- ORDEM DAS COLUNAS ----------------
    colunas_finais = list(df_base.columns)
    if "estoque" in colunas_finais and "cm" in colunas_finais:  # estoque antes de cm
        colunas_finais.remove("estoque")
        colunas_finais.insert(colunas_finais.index("cm"), "estoque")
    if "estoque_caf_total" in colunas_finais and "consumo_medio_caf" in colunas_finais:
        colunas_finais.remove("estoque_caf_total")  # estoque CAF antes do consumo CAF
        colunas_finais.insert(colunas_finais.index("consumo_medio_caf"), "estoque_caf_total")

    return df_base[colunas_finais], df_lotes_fefo, df_estoque_caf_disponivel


def nome_unidade_exibicao(df):
    if "unidade" not in df.columns or df["unidade"].dropna().empty:
        return "Unidade Geral"
    valores = [str(v) for v in df["unidade"].dropna().unique()]
    if len(valores) == 1:
        return valores[0]
    return " / ".join(valores[:3]) + (" ..." if len(valores) > 3 else "")


def assinatura_entradas(estoque, pedidos, pdfs, params):
    def _a(f):
        return (f.name, getattr(f, "size", 0))

    return (
        _a(estoque) if estoque else None,
        tuple(sorted(_a(f) for f in (pedidos or []))),
        tuple(sorted(_a(f) for f in (pdfs or []))),
        params,
    )


# ============================================================
# ORDEM PADRONIZADA DE COLUNAS PARA EXPORTAÇÃO EXCEL = ajustado em 04/11/2026 as 10:00 hs.
# ============================================================
COLUNAS_EXCEL_ORDEM = [
    "unidade",
    "tipo_produto",
    "codigo_produto",
    "produto",
    "estoque",
    "cm",
    "demanda_nao_atendida",
    "PROGRAMA DE SAÚDE",
    "estoque_alvo",
    "cobertura_dias",
    "qtd_recomendada_envio",
    "recomendacao_unidade",
    "tipo_produto_chave",
    "codigo_produto_chave",
    "lote_primeiro_vencer",
    "validade_primeiro_vencer",
    "produto_caf",
    "fator_embalagem",
    "estoque_caf_total",
    "consumo_medio_caf",
    "qtd_autorizada_caf",
    "status_atendimento_caf",
    "Pedido analisado por",
    "qtd_solicitada_pdf",
    "ordem_pdf",
]

COLUNAS_FEFO_ORDEM = [
    "unidade_solicitante",
    "tipo_produto",
    "codigo_produto",
    "produto",
    "PROGRAMA DE SAÚDE",
    "lote",
    "validade",
    "dias_para_vencer",
    "saldo_lote_caf",
    "fator_embalagem",
    "qtd_separar_lote",
    "qtd_recomendada_envio",
    "qtd_autorizada_caf",
    "Pedido analisado por",
    "categoria",
]


def _reordenar_colunas(df, ordem_alvo):
    """Garante a ordenação exata das colunas sem perder campos extras."""
    cols_presentes = [c for c in ordem_alvo if c in df.columns]
    cols_restantes = [c for c in df.columns if c not in cols_presentes]
    return df[cols_presentes + cols_restantes]


# ============================================================
# GERADOR DE EXCEL MULTI-ABAS = ajustado em 04/11/2026 as 10:00 hs.
# ============================================================
# def _formatar_aba(writer, nome_aba, df):
#     ws = writer.sheets[nome_aba]
#     ws.freeze_panes(1, 0)
#     for i, col in enumerate(df.columns):
#         maior = 0
#         if len(df):
#             maior = int(df[col].astype(str).str.len().max() or 0)
#         ws.set_column(i, i, min(50, max(len(str(col)), maior) + 2))
def _formatar_aba(writer, nome_aba, df):
    ws = writer.sheets[nome_aba]
    ws.freeze_panes(1, 0)

    # Largura personalizada de cada coluna
    larguras = {
        "unidade": 6,
        "tipo_produto": 10,
        "codigo_produto": 6,
        "produto": 45,
        "estoque": 10,
        "cm": 10,
        "demanda_nao_atendida": 8,
        "PROGRAMA DE SAÚDE": 18,
        "estoque_alvo": 12,
        "cobertura_dias": 12,
        "qtd_recomendada_envio": 12,
        "recomendacao_unidade": 30,
        "tipo_produto_chave": 10,
        "codigo_produto_chave": 13,
        "lote_primeiro_vencer": 13,
        "validade_primeiro_vencer": 13,
        "produto_caf": 45,
        "fator_embalagem": 10,
        "estoque_caf_total": 10,
        "consumo_medio_caf": 10,
        "qtd_autorizada_caf": 13,
        "status_atendimento_caf": 28,
        "Pedido analisado por": 16,
        "qtd_solicitada_pdf": 12,
        "ordem_pdf": 10,

        # Colunas da aba Separacao_FEFO
        "unidade_solicitante": 20,
        "lote": 18,
        "dias_para_vencer": 15,
        "saldo_lote_caf": 16,
        "qtd_separar_lote": 17,
        "categoria": 18,
    }

    # Formatos numéricos com separador de milhares
    formato_inteiro = writer.book.add_format({
        "num_format": "#,##0"
    })

    formato_decimal_2 = writer.book.add_format({
        "num_format": "#,##0.00"
    })

    formato_decimal_4 = writer.book.add_format({
        "num_format": "#,##0.####"
    })

    formatos_numericos = {
        "estoque": formato_inteiro,
        "cm": formato_decimal_4,
        "demanda_nao_atendida": formato_inteiro,
        "estoque_alvo": formato_decimal_4,
        "cobertura_dias": formato_decimal_4,
        "qtd_recomendada_envio": formato_inteiro,
        "fator_embalagem": formato_inteiro,
        "estoque_caf_total": formato_inteiro,
        "consumo_medio_caf": formato_decimal_2,
        "qtd_autorizada_caf": formato_inteiro,
        "qtd_solicitada_pdf": formato_inteiro,
        "ordem_pdf": formato_inteiro,

        # Campos numéricos da aba FEFO
        "dias_para_vencer": formato_inteiro,
        "saldo_lote_caf": formato_inteiro,
        "qtd_separar_lote": formato_inteiro,
    }

    for i, col in enumerate(df.columns):
        largura = larguras.get(col, 18)
        formato = formatos_numericos.get(col)

        ws.set_column(i, i, largura, formato)

def gerar_excel_completo(resultados_dict, df_fefo):
    output = io.BytesIO()
    with pd.ExcelWriter(
        output,
        engine="xlsxwriter",
        # textos que começam com "=" não podem virar fórmulas
        engine_kwargs={"options": {"strings_to_formulas": False}},
    ) as writer:
        for cat, df_cat in resultados_dict.items():
            if "ordem_pdf" in df_cat.columns:
                df_cat = df_cat.sort_values("ordem_pdf", na_position="last")

            # Aplica a ordenação padronizada das colunas
            df_cat = _reordenar_colunas(df_cat, COLUNAS_EXCEL_ORDEM)

            nome_aba = cat[:31]
            df_cat.to_excel(writer, sheet_name=nome_aba, index=False)
            _formatar_aba(writer, nome_aba, df_cat)

        if df_fefo is not None and not df_fefo.empty:
            # Aplica a ordenação das colunas da aba FEFO
            df_fefo_ord = _reordenar_colunas(df_fefo, COLUNAS_FEFO_ORDEM)
            df_fefo_ord.to_excel(writer, sheet_name="Separacao_FEFO", index=False)
            _formatar_aba(writer, "Separacao_FEFO", df_fefo_ord)

    output.seek(0)
    return output


# ============================================================
# INTERFACE PRINCIPAL
# ============================================================
st.title("📦 Sistema de Automação para Análise de Pedidos")
st.markdown(
    "Carregue a posição do estoque, os pedidos e as requisições em PDF para processar as análises."
)

X_PROGRAMA_INI, X_QTD_INI = X_PROGRAMA_PADRAO, X_QTD_PADRAO

with st.sidebar:
    st.header("⚙️ Configurações")
    DIAS_ALVO = st.number_input(
        "Dias Alvo de Estoque", min_value=15, max_value=90, value=60, step=5
    )
    LIMITE_EXCESSO_DIAS = st.number_input(
        "Limite Excesso (Dias)", min_value=30, max_value=120, value=60, step=5
    )
    DIAS_MINIMOS_VALIDADE = st.number_input(
        "Validade Mínima (Dias)", min_value=0, max_value=180, value=0, step=15
    )
    if DIAS_ALVO > LIMITE_EXCESSO_DIAS:
        st.warning(
            "⚠️ 'Dias Alvo' maior que o 'Limite Excesso': o resultado pode ficar "
            "contraditório. Ajuste os parâmetros."
        )
    eh_adm = str(st.session_state.get("logged_in_registro", "")).startswith("ADM")
    if eh_adm:
        with st.expander("🔧 Calibração da leitura do PDF (ADM)"):
            X_PROGRAMA_INI = st.number_input(
                "Início da coluna Programa (x)", 0, 2000, X_PROGRAMA_PADRAO, step=5
            )
            X_QTD_INI = st.number_input(
                "Início da coluna Quantidade (x)", 0, 2000, X_QTD_PADRAO, step=5
            )
    st.markdown("---")
    st.markdown(f"**Usuário:** {st.session_state.get('logged_in_user', 'Desconhecido')}")
    st.markdown(f"**Registro:** {st.session_state.get('logged_in_registro', '-')}")
    if eh_adm:
        estado = st.session_state.get("auditoria_ok")
        st.caption(
            "Auditoria (Google Sheets): "
            + ("✅ OK" if estado else ("❌ FALHA — veja os Secrets/planilha" if estado is False else "—"))
        )
    if st.button("Sair"):
        encerrar_sessao_uso()
        registrar_evento_sessao("LOGOUT")
        st.session_state.clear()
        st.rerun()
    aplicar_encerramento_automatico()
    marcar_interacao_uso()
    _sinal_de_vida()

col1, col2, col3 = st.columns(3)
with col1:
    st.subheader("1. Estoque CAF")
    file_estoque = st.file_uploader(
        "Estoque CAF (CSV/Excel)",
        type=["csv", "xls", "xlsx"],
        key="upload_estoque",
    )
with col2:
    st.subheader("2. Planilhas de Pedido")
    files_pedidos = st.file_uploader(
        "Planilhas de Pedido",
        type=["csv", "xls", "xlsx"],
        accept_multiple_files=True,
        key="upload_pedidos",
    )
with col3:
    st.subheader("3. Requisição PDF")
    files_requisicao_pdf = st.file_uploader(
        "Requisições (PDF)",
        type=["pdf"],
        accept_multiple_files=True,
        key="upload_pdf",
    )

params_atuais = (
    DIAS_ALVO, LIMITE_EXCESSO_DIAS, DIAS_MINIMOS_VALIDADE, X_PROGRAMA_INI, X_QTD_INI
)
assinatura_atual = assinatura_entradas(
    file_estoque, files_pedidos, files_requisicao_pdf, params_atuais
)

if st.button("🚀 Processar Pedidos", width="stretch", type="primary"):
    tempo_inicio = time.perf_counter()

    if not file_estoque:
        st.warning("⚠️ Faça o upload do Estoque da CAF.")
    elif not files_pedidos:
        st.warning("⚠️ Faça o upload de pelo menos uma planilha de pedido.")
    else:
        try:
            with st.spinner("Processando pedidos e dados FEFO..."):
                hoje = hoje_brasil()
                usuario_analisador = st.session_state.get("logged_in_user", "Desconhecido")
                avisos = []
                tempos = {}

                # ---------- 1. PDF ----------
                _t = time.perf_counter()
                info_pdfs = contar_paginas_pdfs(files_requisicao_pdf)  # papel consumido
                paginas_total = total_paginas(info_pdfs)
                if files_requisicao_pdf:
                    df_pdf, df_pdf_problemas = extrair_pdfs_cacheado(
                        tuple((arq.name, arq.getvalue()) for arq in files_requisicao_pdf),
                        X_PROGRAMA_INI,
                        X_QTD_INI,
                    )
                else:
                    df_pdf, df_pdf_problemas = pd.DataFrame(), pd.DataFrame()
                tempos["Leitura dos PDFs"] = time.perf_counter() - _t

                # TRAVA: PDF enviado mas nenhum item lido -> não analisa a planilha inteira
                if files_requisicao_pdf and df_pdf.empty:
                    st.error(
                        "❌ Nenhum item foi lido dos PDFs de requisição. "
                        "O processamento foi interrompido para não gerar um relatório "
                        "com itens que não foram solicitados."
                    )
                    if not df_pdf_problemas.empty:
                        st.dataframe(df_pdf_problemas, width="stretch")
                    with st.expander("🔍 Diagnóstico da leitura do PDF (envie isto ao suporte)"):
                        st.code(diagnostico_pdf(files_requisicao_pdf))
                    registrar_consumo_papel(info_pdfs)
                    registrar_evento_sessao(
                        "ERRO_PDF_VAZIO",
                        f"{len(files_requisicao_pdf)} PDF(s) ({paginas_total} pág.) sem itens legíveis",
                    )
                    st.stop()

                # ---------- 2. Estoque CAF ----------
                _t = time.perf_counter()
                df_estoque_caf = ler_arquivo_seguro(file_estoque)
                if df_estoque_caf is None:
                    st.stop()

                df_estoque_caf = padronizar_colunas(df_estoque_caf)
                coluna_saldo_lote = next(
                    (c for c in ("quantidade", "quantidade_estoque_lote")
                     if c in df_estoque_caf.columns),
                    None,
                )
                faltantes_caf = [
                    c for c in ("tipo_produto", "produto", "lote", "validade")
                    if c not in df_estoque_caf.columns
                ]
                if coluna_saldo_lote is None:
                    faltantes_caf.append("quantidade (ou quantidade_estoque_lote)")
                if faltantes_caf:
                    st.error(
                        f"❌ A planilha de Estoque CAF está sem as colunas: {faltantes_caf}. "
                        f"Colunas encontradas: {list(df_estoque_caf.columns)}"
                    )
                    st.stop()

                df_estoque_caf["saldo_lote_caf"] = numero_br_para_float(
                    df_estoque_caf[coluna_saldo_lote]
                )
                df_estoque_caf["validade_dt"] = pd.to_datetime(
                    df_estoque_caf["validade"], dayfirst=True, errors="coerce"
                )
                if "fator_embalagem" not in df_estoque_caf.columns:
                    df_estoque_caf["fator_embalagem"] = 1
                df_estoque_caf["fator_embalagem"] = (
                    pd.to_numeric(df_estoque_caf["fator_embalagem"], errors="coerce")
                    .fillna(1)
                    .clip(lower=1)
                )

                data_minima_validade = hoje + pd.Timedelta(days=DIAS_MINIMOS_VALIDADE)
                df_estoque_caf_valido = df_estoque_caf[
                    (df_estoque_caf["saldo_lote_caf"] > 0)
                    & (df_estoque_caf["validade_dt"].notna())
                    & (df_estoque_caf["validade_dt"] >= data_minima_validade)
                ].copy()

                if "palete" in df_estoque_caf_valido.columns:
                    paletes = (
                        df_estoque_caf_valido["palete"]
                        .astype(str)
                        .str.strip()
                        .str.replace(r"\.0$", "", regex=True)
                    )
                    df_estoque_caf_valido = df_estoque_caf_valido[
                        ~paletes.isin([str(p) for p in PALETES_EXCLUIDOS])
                    ].copy()

                if df_estoque_caf_valido.empty:
                    st.error(
                        "❌ Nenhum lote do estoque da CAF está disponível "
                        "(saldo > 0, validade preenchida e dentro da validade mínima)."
                    )
                    st.stop()

                df_estoque_caf_disponivel = df_estoque_caf_valido.copy()
                tempos["Preparo do estoque"] = time.perf_counter() - _t

                # ---------- 3. Planilhas -> categorias ----------
                arquivos_mapeados = {}
                nao_reconhecidos = []
                for file_pedido in files_pedidos:
                    nome = compactar_nome(file_pedido.name)
                    reconhecido = False
                    for cat, keywords in CATEGORIAS_KEYWORDS.items():
                        if any(compactar_nome(kw) in nome for kw in keywords):
                            if cat in arquivos_mapeados:
                                avisos.append(
                                    f"Mais de uma planilha para '{cat}': "
                                    f"'{arquivos_mapeados[cat].name}' foi substituída por "
                                    f"'{file_pedido.name}'. Envie apenas uma por categoria."
                                )
                            arquivos_mapeados[cat] = file_pedido
                            reconhecido = True
                            break
                    if not reconhecido:
                        nao_reconhecidos.append(file_pedido.name)

                if nao_reconhecidos:
                    avisos.append(
                        "Planilha(s) ignorada(s) por nome não reconhecido: "
                        + ", ".join(nao_reconhecidos)
                        + ". O nome deve conter 'saude mental', 'mmh' ou 'medicamento'."
                    )
                if not arquivos_mapeados:
                    st.error(
                        "❌ Nenhuma planilha de pedido foi reconhecida pelo nome do arquivo. "
                        "O nome deve conter 'saude mental', 'mmh' ou 'medicamento'."
                    )
                    st.stop()

                resultados_categorias = {}
                todas_lotes_fefo = []
                for categoria in ORDEM_PROCESSAMENTO:
                    if categoria not in arquivos_mapeados:
                        continue
                    file_pedido = arquivos_mapeados[categoria]
                    df_pedido_bruto = ler_arquivo_seguro(file_pedido)
                    if df_pedido_bruto is None:
                        continue

                    _t = time.perf_counter()
                    (
                        df_base_cat,
                        df_lotes_cat,
                        df_estoque_caf_disponivel,
                    ) = processar_categoria(
                        df_pedido_bruto,
                        df_estoque_caf_disponivel,
                        hoje,
                        DIAS_ALVO,
                        LIMITE_EXCESSO_DIAS,
                        usuario_analisador,
                        df_pdf=df_pdf,
                    )
                    tempos[f"Análise {categoria}"] = time.perf_counter() - _t

                    if df_base_cat is None:
                        avisos.append(f"A categoria '{categoria}' não pôde ser processada.")
                        continue

                    resultados_categorias[categoria] = df_base_cat
                    if df_lotes_cat is not None and not df_lotes_cat.empty:
                        df_lotes_cat["categoria"] = categoria
                        todas_lotes_fefo.append(df_lotes_cat)

                # ---------- 4. Conferências cruzadas ----------
                df_pdf_nao_encontrados = pd.DataFrame()
                if not df_pdf.empty:
                    cods_por_categoria = {}
                    for cat, _df in resultados_categorias.items():
                        if "codigo_produto" in _df.columns:
                            cods_por_categoria[cat] = set(
                                _df["codigo_produto"].apply(limpar_codigo_produto)
                            )
                    todos_cods = set().union(*cods_por_categoria.values()) if cods_por_categoria else set()
                    cods_pdf = df_pdf["codigo_produto"].apply(limpar_codigo_produto)
                    df_pdf_nao_encontrados = df_pdf.loc[
                        ~cods_pdf.isin(todos_cods),
                        ["codigo_produto", "produto_pdf", "PROGRAMA DE SAÚDE", "qtd_solicitada_pdf"],
                    ].reset_index(drop=True)

                    repetidos = {
                        c for c in todos_cods
                        if sum(c in s for s in cods_por_categoria.values()) > 1
                    }
                    if repetidos:
                        avisos.append(
                            "Códigos presentes em mais de uma categoria (a quantidade do PDF "
                            "foi aplicada em cada uma): " + ", ".join(sorted(repetidos)[:15])
                        )

                tempo_execucao = time.perf_counter() - tempo_inicio

                st.session_state["resultados_categorias"] = resultados_categorias
                st.session_state["df_lotes_fefo_total"] = (
                    pd.concat(todas_lotes_fefo, ignore_index=True)
                    if todas_lotes_fefo
                    else pd.DataFrame()
                )
                st.session_state["tempo_execucao"] = tempo_execucao
                st.session_state["total_itens_pdf"] = len(df_pdf) if not df_pdf.empty else None
                st.session_state["itens_pdf_nao_encontrados"] = df_pdf_nao_encontrados
                st.session_state["itens_pdf_problemas"] = df_pdf_problemas
                st.session_state["avisos_processamento"] = avisos
                st.session_state["assinatura_resultado"] = assinatura_atual
                st.session_state["id_execucao"] = time.time()
                st.session_state["_cache_pdf"] = {}
                st.session_state["meta_resultado"] = {
                    "hora": agora_brasil().strftime("%d/%m/%Y %H:%M"),
                    "estoque": file_estoque.name,
                    "pedidos": [f.name for f in files_pedidos],
                    "pdfs": [f.name for f in (files_requisicao_pdf or [])],
                }

                # ---------- 5. Excel (gerado uma única vez) ----------
                _t = time.perf_counter()
                if resultados_categorias:
                    st.session_state["excel_bytes"] = gerar_excel_completo(
                        resultados_categorias, st.session_state["df_lotes_fefo_total"]
                    ).getvalue()
                else:
                    st.session_state.pop("excel_bytes", None)
                tempos["Geração do Excel"] = time.perf_counter() - _t

                # ---------- 6. Auditoria ----------
                _t = time.perf_counter()
                unidade_log = (
                    nome_unidade_exibicao(pd.concat(resultados_categorias.values(), ignore_index=True))
                    if resultados_categorias
                    else ""
                )
                registrar_consumo_papel(info_pdfs, unidade=unidade_log)
                registrar_economia(resultados_categorias, unidade_log, assinatura_atual)
                registrar_evento_sessao(
                    "PROCESSAMENTO",
                    f"{len(files_pedidos)} planilha(s) de pedido; "
                    f"{len(files_requisicao_pdf or [])} PDF(s) ({paginas_total} pág.); "
                    f"{tempo_execucao:.1f}s",
                )
                tempos["Gravação do log (Google Sheets)"] = time.perf_counter() - _t
                st.session_state["tempos_etapas"] = tempos
                st.success("✅ Processamento concluído!")
        except Exception as e:
            logger.exception("Erro no processamento")
            registrar_evento_sessao(
                "ERRO_PROCESSAMENTO", f"{type(e).__name__}: {str(e)[:200]}"
            )
            st.error(
                "❌ Ocorreu um erro ao processar os arquivos. Confira se as planilhas "
                "e o estoque estão no formato padrão e tente novamente. "
                f"Detalhe técnico: {type(e).__name__}: {e}"
            )

# ============================================================
# RESULTADOS, EFICIÊNCIA E EXPORTAÇÃO
# ============================================================
if "resultados_categorias" in st.session_state:
    resultados = st.session_state["resultados_categorias"]
    if not resultados:
        st.error(
            "❌ Nenhuma categoria gerou resultado. Verifique as mensagens acima e os arquivos enviados."
        )
        st.stop()

    df_lotes_fefo_total = st.session_state.get("df_lotes_fefo_total", pd.DataFrame())
    tempo_exec = st.session_state.get("tempo_execucao", 0.0)

    df_consolidado = pd.concat(resultados.values(), ignore_index=True)
    if df_consolidado.empty:
        st.warning(
            "⚠️ Nenhum item das planilhas coincide com os itens dos PDFs de requisição. "
            "Verifique se os PDFs e as planilhas são do mesmo pedido."
        )
        nao_enc = st.session_state.get("itens_pdf_nao_encontrados")
        if nao_enc is not None and not nao_enc.empty:
            st.dataframe(nao_enc, width="stretch")
        st.stop()
    if "ordem_pdf" in df_consolidado.columns:
        df_consolidado = df_consolidado.sort_values("ordem_pdf", na_position="last")

    unidade_nome = nome_unidade_exibicao(df_consolidado)

    # ---- Proteção contra exportar resultado de outra análise ----
    desatualizado = st.session_state.get("assinatura_resultado") != assinatura_atual
    meta = st.session_state.get("meta_resultado", {})
    st.markdown("---")
    st.info(
        f"📌 **Resultado referente a:** {unidade_nome} · processado em {meta.get('hora', '-')} · "
        f"estoque: {meta.get('estoque', '-')}"
    )
    if desatualizado:
        st.warning(
            "⚠️ Os arquivos ou parâmetros mudaram desde o último processamento. "
            "Os resultados abaixo são da análise ANTERIOR e os downloads foram bloqueados. "
            "Clique em 'Processar Pedidos' novamente."
        )

    for aviso in st.session_state.get("avisos_processamento", []):
        st.warning(f"⚠️ {aviso}")

    total_itens_analisados = st.session_state.get("total_itens_pdf") or len(df_consolidado)

    st.subheader("⚡ Eficiência do Processamento")
    m_col1, m_col2, m_col3, m_col4 = st.columns(4)
    with m_col1:
        st.metric("Tempo de Processamento", f"{tempo_exec:.2f} s")
    with m_col2:
        st.metric("Total Itens Analisados", total_itens_analisados)
    with m_col3:
        qtd_atendida = int(
            df_consolidado["status_atendimento_caf"]
            .astype(str)
            .str.startswith("ATENDER")
            .sum()
        )
        st.metric("Itens Atendidos", qtd_atendida)
    with m_col4:
        st.metric("Categorias Processadas", len(resultados))

    tempos_etapas = st.session_state.get("tempos_etapas", {})
    if tempos_etapas:
        st.caption(
            "⏱️ Tempo por etapa: "
            + " | ".join(f"{k}: {v:.1f}s" for k, v in tempos_etapas.items())
        )

    # nao_enc = st.session_state.get("itens_pdf_nao_encontrados")
    # if nao_enc is not None and not nao_enc.empty:
    #     st.warning(
    #         f"⚠️ {len(nao_enc)} item(ns) da requisição em PDF NÃO foram encontrados "
    #         "em nenhuma planilha de pedido e ficaram FORA da análise:"
    #     )
    #     st.dataframe(nao_enc, width="stretch")

    problemas_pdf = st.session_state.get("itens_pdf_problemas")
    if problemas_pdf is not None and not problemas_pdf.empty:
        st.warning(
            f"⚠️ {len(problemas_pdf)} linha(s) do PDF não puderam ser lidas com segurança "
            "e ficaram FORA da análise. Confira no documento original:"
        )
        st.dataframe(problemas_pdf, width="stretch")

    st.markdown("---")
    st.subheader("📊 Visualização por Categoria")

    abas = st.tabs(list(resultados.keys()) + ["Consolidado Geral"])
    for i, (cat_nome, df_cat) in enumerate(resultados.items()):
        with abas[i]:
            if "ordem_pdf" in df_cat.columns:
                df_cat = df_cat.sort_values("ordem_pdf", na_position="last")
            st.dataframe(df_cat, width="stretch")

    with abas[-1]:
        st.dataframe(df_consolidado, width="stretch")

    st.markdown("---")
    st.subheader("📥 Exportação de Resultados")

    exp_col1, exp_col2 = st.columns(2)

    with exp_col1:
        st.markdown("**1. Planilha Completa em Excel**")
        excel_bytes = st.session_state.get("excel_bytes")
        if excel_bytes is None:
            excel_bytes = gerar_excel_completo(resultados, df_lotes_fefo_total).getvalue()
        st.download_button(
            label="📊 Baixar Relatório Completo (Excel)",
            data=excel_bytes,
            file_name="Analise_Pedidos_CAF_Completo.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            disabled=desatualizado,
            on_click=_ao_baixar_excel,
            args=(unidade_nome,),
        )
        if st.session_state.get("_encerrar_em"):
            _encerramento_automatico()

    with exp_col2:
        st.markdown("**2. Documento em PDF (para HORUS / CAF)**")

        opcoes_categoria = ["Consolidado (Todos)"] + list(resultados.keys())
        categoria_selecionada = st.selectbox(
            "Selecione a Categoria do Relatório PDF:",
            options=opcoes_categoria,
        )
        num_req_pdf = st.text_input(
            "Número da Requisição (Opcional):", value="S/N", key="input_num_req"
        )
        analista_nome = st.session_state.get("logged_in_user", "Farmacêutico")

        if categoria_selecionada == "Consolidado (Todos)":
            df_pdf_target = df_consolidado
            nome_cat_titulo = "Consolidado"
        else:
            df_pdf_target = resultados[categoria_selecionada]
            nome_cat_titulo = categoria_selecionada

        # O PDF só é regenerado quando categoria/requisição mudam
        cache_pdf = st.session_state.setdefault("_cache_pdf", {})
        chave_pdf = (nome_cat_titulo, num_req_pdf, unidade_nome, st.session_state.get("id_execucao"))
        if chave_pdf not in cache_pdf:
            cache_pdf.clear()
            try:
                cache_pdf[chave_pdf] = gerar_pdf_atendimento(
                    df_resultado=df_pdf_target,
                    nome_unidade=unidade_nome,
                    num_requisicao=num_req_pdf,
                    usuario_analista=analista_nome,
                    titulo_cat=nome_cat_titulo,
                ).getvalue()
            except Exception as e:
                logger.exception("Erro ao gerar PDF")
                registrar_evento_sessao("ERRO_PDF_SAIDA", f"{type(e).__name__}: {str(e)[:200]}")
                st.error(f"❌ Não foi possível gerar o PDF: {type(e).__name__}: {e}")
        pdf_bytes = cache_pdf.get(chave_pdf)

        if pdf_bytes:
            st.download_button(
                label=f"📄 Baixar PDF ({nome_cat_titulo})",
                data=pdf_bytes,
                file_name=(
                    "Recomendacao_"
                    + re.sub(r"[^A-Za-z0-9_-]+", "_", f"{nome_cat_titulo}_{unidade_nome}")
                    + ".pdf"
                ),
                mime="application/pdf",
                width="stretch",
                type="primary",
                disabled=desatualizado,
                on_click=registrar_evento_sessao,
                args=("DOWNLOAD_PDF", f"{nome_cat_titulo} | {unidade_nome} | Req {num_req_pdf}"),
            )
