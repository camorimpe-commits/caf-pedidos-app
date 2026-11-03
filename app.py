import io
import re
import time
import unicodedata
import numpy as np
import pandas as pd
import pdfplumber
import streamlit as st
import streamlit.components.v1 as components
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from datetime import datetime, timedelta, timezone
import gspread
from google.oauth2.service_account import Credentials

# ============================================================
# CONFIGURAÇÕES DA PÁGINA
# ============================================================
st.set_page_config(
    page_title="Automação CAF - Análise de Pedidos",
    page_icon="📦",
    layout="wide",
)
# clarity_code = """
# <script type="text/javascript">
#     (function(c,l,a,r,i,t,y){
#         c[a]=c[a]||function(){(c[a].q=c[a].q||[]).push(arguments)};
#         t=l.createElement(r);t.async=1;t.src="https://www.clarity.ms/tag/"+i;
#         y=l.getElementsByTagName(r)[0];y.parentNode.insertBefore(t,y);
#     })(window, document, "clarity", "script", "z7vq07vcxv");
# </script>
# """
# components.html(clarity_code, height=0, width=0)

# ============================================================
# RASTREAMENTO - MICROSOFT CLARITY
# ============================================================
clarity_code = """
<script>
    (function() {
        var parentDoc = window.parent.document;
        if (!parentDoc.getElementById('clarity-script')) {
            var script = parentDoc.createElement('script');
            script.id = 'clarity-script';
            script.type = 'text/javascript';
            script.async = true;
            script.src = "https://www.clarity.ms/tag/z7vq07vcxv";
            parentDoc.head.appendChild(script);
        }
    })();
</script>
"""
try:
    # st.components.v1.html foi descontinuado; st.iframe é o substituto oficial
    st.iframe(clarity_code.strip(), height=1)
except Exception:
    try:
        components.html(clarity_code, height=0, width=0)
    except Exception:
        pass  # o rastreamento é opcional: nunca pode derrubar o app

# ============================================================
# ESTILO E DESIGN DE FUNDO
# ============================================================
url_imagem_fundo = "https://images.unsplash.com/photo-1576091160399-112ba8d25d1d?q=80&w=1920&auto=format&fit=crop"
st.markdown(
    f"""
    <style>
    .stApp {{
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
# AUTENTICAÇÃO INDIVIDUAL / AUDITORIA
# ============================================================
USUARIOS = {
    "16805": {"nome": "Gabrielle Moura", "registro": "CRF: 16805"},
    "4159": {"nome": "Cláudia Galvão", "registro": "CRF: 4159"},
    "9559": {"nome": "Andreza Ferreira", "registro": "CRF: 9559"},
    "180681": {"nome": "Cristiano Amorim", "registro": "ADM: 180681"},
}

# ============================================================
# REGISTRO DE ACESSOS NO GOOGLE SHEETS
# ============================================================
FUSO_BRASIL = timezone(timedelta(hours=-3))
ESCOPOS_GOOGLE = ["https://www.googleapis.com/auth/spreadsheets"]


@st.cache_resource(show_spinner=False)
def _conectar_aba_acessos():
    credenciais = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=ESCOPOS_GOOGLE
    )
    cliente = gspread.authorize(credenciais)
    planilha = cliente.open_by_key(st.secrets["planilha_acessos"]["id"])
    return planilha.worksheet("acessos")


def registrar_evento(evento, identificador="", nome="", registro="", detalhes=""):
    """Grava uma linha na planilha. Nunca derruba o app se der erro."""
    try:
        aba = _conectar_aba_acessos()
        aba.append_row(
            [
                datetime.now(FUSO_BRASIL).strftime("%Y-%m-%d %H:%M:%S"),
                str(identificador)[:30],
                nome,
                registro,
                evento,
                detalhes,
            ],
            value_input_option="RAW",
        )
        return True
    except Exception as e:
        _conectar_aba_acessos.clear()  # força reconectar na próxima tentativa
        print(f"[registrar_evento] Falha ao gravar no Google Sheets: {e}")
        return False

def check_password():
    try:
        senhas = st.secrets["usuarios"]
    except Exception:
        st.error(
            "⚠️ As senhas individuais não foram configuradas no Streamlit Secrets."
        )
        st.info(
            "Em Settings → Secrets, crie a seção [usuarios] e cadastre uma senha para cada CRF/ADM."
        )
        return False

    # def password_entered():
    #     identificador = st.session_state.get("login_usuario", "").strip()
    #     senha = st.session_state.get("login_senha", "")

    #     if identificador not in USUARIOS:
    #         st.session_state["password_correct"] = False
    #         return

    #     try:
    #         senha_correta = str(senhas[identificador])
    #     except Exception:
    #         st.session_state["password_correct"] = False
    #         return

    #     if senha == senha_correta:
    #         dados_usuario = USUARIOS[identificador]
    #         st.session_state["password_correct"] = True
    #         st.session_state["logged_in_user"] = dados_usuario["nome"]
    #         st.session_state["logged_in_registro"] = dados_usuario["registro"]
    #         st.session_state["logged_in_id"] = identificador
    #         st.session_state.pop("login_senha", None)            
    #     else:
    #         st.session_state["password_correct"] = False
    def password_entered():
        identificador = st.session_state.get("login_usuario", "").strip()
        senha = st.session_state.get("login_senha", "")

        if identificador not in USUARIOS:
            st.session_state["password_correct"] = False
            if identificador and senha:
                registrar_evento(
                    "LOGIN_FALHA",
                    identificador=identificador,
                    detalhes="CRF/ADM não cadastrado",
                )
            return

        dados_usuario = USUARIOS[identificador]

        try:
            senha_correta = str(senhas[identificador])
        except Exception:
            st.session_state["password_correct"] = False
            return

        if senha == senha_correta:
            st.session_state["password_correct"] = True
            st.session_state["logged_in_user"] = dados_usuario["nome"]
            st.session_state["logged_in_registro"] = dados_usuario["registro"]
            st.session_state["logged_in_id"] = identificador
            st.session_state.pop("login_senha", None)
            registrar_evento(
                "LOGIN_OK",
                identificador=identificador,
                nome=dados_usuario["nome"],
                registro=dados_usuario["registro"],
            )
        else:
            st.session_state["password_correct"] = False
            if senha:  # evita registrar tentativa com senha vazia
                registrar_evento(
                    "LOGIN_FALHA",
                    identificador=identificador,
                    nome=dados_usuario["nome"],
                    registro=dados_usuario["registro"],
                    detalhes="Senha incorreta",
                )
                
    if not st.session_state.get("password_correct", False):
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown(
            "<h1 style='text-align: center; color: #1e293b;'>💊 FarmaHub | Gestão CAF</h1>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<p style='text-align: center; color: #64748b;'>Automação de Pedidos e Controle Inteligente</p>",
            unsafe_allow_html=True,
        )

        col1, col2, col3 = st.columns([1, 1.5, 1])
        with col2:
            st.text_input("CRF / ADM", key="login_usuario")
            st.text_input(
                "Senha",
                type="password",
                on_change=password_entered,
                key="login_senha",
            )
            st.button(
                "Entrar",
                on_click=password_entered,
                width="stretch",
                type="primary",
            )

            if st.session_state.get("password_correct") is False:
                st.error("😕 CRF/ADM ou senha incorretos.")
        return False

    return True


if not check_password():
    st.stop()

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
# PARÂMETROS E CONSTANTES
# ============================================================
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


# ============================================================
# EXTRAÇÃO DO PDF MANTENDO A ORDEM ORIGINAL
# ============================================================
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
                        linhas = {}
                        for w in words:
                            linhas.setdefault(round(w["top"] / 3) * 3, []).append(w)
                        for top in sorted(linhas)[:max_linhas]:
                            ws = sorted(linhas[top], key=lambda x: x["x0"])
                            amostra.append(
                                " | ".join(f"{w['text']}@{int(w['x0'])}" for w in ws)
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


@st.cache_data(show_spinner=False, max_entries=8)
def extrair_pdfs_cacheado(arquivos, x_programa, x_qtd):
    """Lê os PDFs uma vez por conteúdo: reprocessar os mesmos PDFs fica instantâneo."""
    objs = []
    for nome, dados in arquivos:
        b = io.BytesIO(dados)
        b.name = nome
        objs.append(b)
    return extrair_dados_pdf_multiplos(objs, x_programa, x_qtd)


def extrair_dados_pdf_multiplos(files_pdf, x_programa=350, x_qtd=490):
    dados_processados = []
    ordem_global = 0

    for file_pdf in files_pdf:
        file_pdf.seek(0)
        with pdfplumber.open(file_pdf) as pdf:
            for pagina in pdf.pages:
                words = pagina.extract_words()
                linhas_dict = {}
                for w in words:
                    top_key = round(w["top"] / 3) * 3
                    if top_key not in linhas_dict:
                        linhas_dict[top_key] = []
                    linhas_dict[top_key].append(w)

                for top in sorted(linhas_dict.keys()):
                    linha_words = sorted(
                        linhas_dict[top], key=lambda x: x["x0"]
                    )
                    texto_linha = " ".join([w["text"] for w in linha_words])

                    if (
                        "Justificativa:" in texto_linha
                        or "Página" in texto_linha
                        or (
                            "Produto" in texto_linha
                            and "Programa" in texto_linha
                        )
                    ):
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
                    if match_cod and txt_qtd:
                        codigo = match_cod.group(1)
                        nome_produto = match_cod.group(2).strip()
                        try:
                            qtd_requisicao = int(
                                txt_qtd.replace(".", "").replace(",", "")
                            )
                        except ValueError:
                            qtd_requisicao = 0

                        dados_processados.append({
                            "ordem_pdf": ordem_global,
                            "codigo_produto": codigo,
                            "produto_pdf": nome_produto,
                            "PROGRAMA DE SAÚDE": txt_prog,
                            "qtd_solicitada_pdf": qtd_requisicao,
                        })
                        ordem_global += 1

    if not dados_processados:
        return pd.DataFrame()

    df_pdf_concat = pd.DataFrame(dados_processados)
    return df_pdf_concat.groupby("codigo_produto", as_index=False).agg({
        "ordem_pdf": "min",
        "produto_pdf": "first",
        "PROGRAMA DE SAÚDE": "first",
        "qtd_solicitada_pdf": "sum",
    })


# ============================================================
# GERADOR DE PDF DA RECOMENDAÇÃO
# ============================================================
def gerar_pdf_atendimento(
    df_resultado, nome_unidade, num_requisicao, usuario_analista, titulo_cat=""
):
    buffer = io.BytesIO()

    if "ordem_pdf" in df_resultado.columns:
        df_resultado = df_resultado.sort_values(
            "ordem_pdf", na_position="last"
        )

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

    estilo_celula_status = ParagraphStyle(
        "CelulaStatusPDF", parent=styles["Normal"], fontSize=7.5, leading=9.5
    )

    titulo_doc = (
        f"<b>RELATÓRIO DE RECOMENDAÇÃO DE ATENDIMENTO - CAF ({titulo_cat})</b>"
        if titulo_cat
        else "<b>RELATÓRIO DE RECOMENDAÇÃO DE ATENDIMENTO - CAF</b>"
    )
    elements.append(Paragraph(titulo_doc, estilo_titulo))

    info_texto = f"<b>Unidade:</b> {nome_unidade} | <b>Req N°:</b> {num_requisicao} | <b>Analisado por:</b> {usuario_analista}"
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
            Paragraph(str(row.get("produto", "")), estilo_celula),
            Paragraph(str(row.get("PROGRAMA DE SAÚDE", "")), estilo_celula),
            str(int(row.get("qtd_autorizada_caf", 0))),
            Paragraph(
                str(row.get("status_atendimento_caf", "")), estilo_celula_status
            ),
        ])

    tabela = Table(
        dados_tabela, colWidths=[45, 310, 175, 50, 220], repeatRows=1
    )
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
# GERADOR DE EXCEL MULTI-ABAS
# ============================================================
def gerar_excel_completo(resultados_dict, df_fefo):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        for cat, df_cat in resultados_dict.items():
            if "ordem_pdf" in df_cat.columns:
                df_cat = df_cat.sort_values("ordem_pdf", na_position="last")
            nome_aba = cat[:31]
            df_cat.to_excel(writer, sheet_name=nome_aba, index=False)

        if not df_fefo.empty:
            df_fefo.to_excel(
                writer, sheet_name="Separacao_FEFO", index=False
            )

    output.seek(0)
    return output


# ============================================================
# FUNÇÕES DE PROCESSAMENTO
# ============================================================
@st.cache_data(show_spinner=False)
def ler_arquivo_seguro(file_obj, filename):
    try:
        if filename.lower().endswith((".xls", ".xlsx")):
            return pd.read_excel(file_obj)
        else:
            raw = file_obj.getvalue()
            try:
                raw.decode("utf-8")
                codificacao = "utf-8"
            except UnicodeDecodeError:
                codificacao = "latin-1"
            return pd.read_csv(io.BytesIO(raw), sep=";", encoding=codificacao)
    except Exception as e:
        st.error(f"Erro ao ler o arquivo {filename}: {e}")
        return None


def normalizar_texto(texto):
    texto = unicodedata.normalize("NFKD", str(texto))
    return texto.encode("ascii", "ignore").decode("utf-8").lower()


def padronizar_colunas(df):
    df = df.copy()
    df.columns = (
        df.columns.astype(str)
        .str.strip()
        .str.lower()
        .str.replace(" ", "_", regex=False)
    )
    return df.loc[:, ~df.columns.str.contains("^unnamed", case=False)]


def numero_br_para_float(serie):
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce").fillna(0).clip(lower=0)
    return (
        pd.to_numeric(
            serie.astype(str)
            .str.strip()
            .str.replace(".", "", regex=False)
            .str.replace(",", ".", regex=False),
            errors="coerce",
        )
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


# def calcular_recomendacao_e_qtd(row, DIAS_ALVO, LIMITE_EXCESSO_DIAS):
#     cm = row["cm"]
#     estoque = row["estoque"]
#     demanda = row.get("demanda_nao_atendida", 0)
#     cobertura_dias = row["cobertura_dias"]
#     necessidade_bruta = row["necessidade_bruta"]

#     if cobertura_dias > LIMITE_EXCESSO_DIAS:
#         return 0, "BLOQUEAR ENVIO - ESTOQUE ACIMA DO NECESSÁRIO"
#     if cm == 0 and estoque > 0 and demanda == 0:
#         return 0, "NÃO ENVIAR - ESTOQUE PARADO"
#     # AJUSTE AQUI: Pega a quantidade do PDF/Pedido caso a necessidade_bruta seja 0
#     if cm == 0 and estoque == 0 and demanda == 0:
#         qtd_solicitada = row.get("qtd_solicitada_pdf", necessidade_bruta)
#         qtd_atender = int(np.ceil(np.maximum(0, qtd_solicitada)))
#         return qtd_atender, "ENVIAR - ATENDIMENTO POR ESTOQUE LOGÍSTICO"  # <--- SEU TEXTO AQUI    
#     # if cm == 0 and estoque == 0 and demanda == 0:
#     #     return 0, "NÃO ENVIAR - SEM CONSUMO HISTÓRICO"

#     qtd_recomendada = int(np.ceil(np.maximum(0, necessidade_bruta)))
#     if cm == 0 and estoque == 0 and demanda > 0:
#         return qtd_recomendada, "ENVIAR - DEMANDA NÃO ATENDIDA"
#     if qtd_recomendada <= 0:
#         return 0, "NÃO ENVIAR - COBERTURA SUFICIENTE"
#     if cobertura_dias < 15:
#         return qtd_recomendada, "ENVIAR - PRIORIDADE ALTA"
#     if cobertura_dias < DIAS_ALVO:
#         return qtd_recomendada, f"ENVIAR COMPLEMENTO PARA {DIAS_ALVO} DIAS"

#     return 0, "ANALISAR"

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
    
    # CORREÇÃO AQUI:
    if cm == 0 and estoque == 0 and demanda == 0:
        # Define 1 (ou a quantidade do pedido que você queira forçar a consultar) 
        # para que o sistema não zer e permita a verificação no estoque CAF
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

def ajustar_qtd_por_fator_embalagem(qtd, fator, estoque_disponivel):
    qtd = max(0, int(np.floor(float(qtd or 0))))
    estoque_disponivel = max(0, int(np.floor(float(estoque_disponivel or 0))))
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

#### PROCESSAR CATEGORIA ##############

def processar_categoria(
    df_pedido,
    df_estoque_caf_disponivel,
    hoje,
    DIAS_ALVO,
    LIMITE_EXCESSO_DIAS,
    usuario_analisador,
):
    df = padronizar_colunas(df_pedido)
    colunas_pedido = ["unidade", "tipo_produto", "produto", "cm", "estoque"]
    faltantes = [col for col in colunas_pedido if col not in df.columns]

    if faltantes:
        st.error(f"A planilha está sem as colunas obrigatórias: {faltantes}")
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
    df["demanda_nao_atendida"] = numero_br_para_float(
        df["demanda_nao_atendida"]
    )

    chaves_agrupamento = ["unidade", "tipo_produto", "produto"]
    if "codigo_produto" in df.columns:
        chaves_agrupamento = [
            "unidade",
            "tipo_produto",
            "codigo_produto",
            "produto",
        ]

    df_base = df.groupby(chaves_agrupamento, as_index=False).agg(
        cm=("cm", "max"),
        estoque=("estoque", "sum"),
        demanda_nao_atendida=("demanda_nao_atendida", "sum"),
        **(
            {"PROGRAMA DE SAÚDE": ("PROGRAMA DE SAÚDE", "first")}
            if "PROGRAMA DE SAÚDE" in df.columns
            else {}
        ),
    )

    fator_alvo = DIAS_ALVO / DIAS_MES
    df_base["estoque_alvo"] = df_base["cm"] * fator_alvo
    df_base["necessidade_bruta"] = (
        df_base["estoque_alvo"]
        + df_base["demanda_nao_atendida"]
        - df_base["estoque"]
    )
    df_base["cobertura_dias"] = np.where(
        df_base["cm"] > 0, (df_base["estoque"] / df_base["cm"]) * DIAS_MES, 0
    )

    df_base[["qtd_recomendada_envio", "recomendacao_unidade"]] = df_base.apply(
        lambda r: calcular_recomendacao_e_qtd(
            r, DIAS_ALVO, LIMITE_EXCESSO_DIAS
        ),
        axis=1,
        result_type="expand",
    )

    df_base["tipo_produto_chave"] = df_base["tipo_produto"].apply(
        limpar_texto_chave
    )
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
                df_estoque_caf_disponivel["codigo_produto"],
                limpar_codigo_produto,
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
    # -------------------------------------------------------------------
    # GARANTE A LEITURA DO CONSUMO MÉDIO DO ESTOQUE CAF
    # -------------------------------------------------------------------
    col_cm_caf = "consumo_medio" if "consumo_medio" in df_estoque_caf_disponivel.columns else "cm"
    if col_cm_caf in df_estoque_caf_disponivel.columns:
        df_estoque_caf_disponivel["consumo_medio_caf"] = numero_br_para_float(
            df_estoque_caf_disponivel[col_cm_caf]
        )
    else:
        df_estoque_caf_disponivel["consumo_medio_caf"] = 0.0

    estoque_caf_resumo = df_estoque_caf_disponivel.groupby(
        chaves_merge, as_index=False
    ).agg(
        estoque_caf_total=("saldo_lote_caf", "sum"),
        lote_primeiro_vencer=("lote", "first"),
        validade_primeiro_vencer=("validade_dt", "first"),
        produto_caf=("produto", "first"),
        fator_embalagem=("fator_embalagem", "first"),
        consumo_medio_caf=("consumo_medio_caf", "max"),  # <--- INCLUÍDO AQUI
    )

    df_base = df_base.merge(estoque_caf_resumo, on=chaves_merge, how="left")
    df_base["estoque_caf_total"] = df_base["estoque_caf_total"].fillna(0)
    df_base["lote_primeiro_vencer"] = df_base["lote_primeiro_vencer"].fillna(
        "SEM LOTE DISPONÍVEL"
    )
    df_base["fator_embalagem"] = (
        pd.to_numeric(df_base["fator_embalagem"], errors="coerce")
        .fillna(1)
        .clip(lower=1)
    )
    # Trata valores vazios/nulos do consumo médio da CAF trazidos no merge
    df_base["consumo_medio_caf"] = df_base["consumo_medio_caf"].fillna(0)
    # estoque_caf_resumo = df_estoque_caf_disponivel.groupby(
    #     chaves_merge, as_index=False
    # ).agg(
    #     estoque_caf_total=("saldo_lote_caf", "sum"),
    #     lote_primeiro_vencer=("lote", "first"),
    #     validade_primeiro_vencer=("validade_dt", "first"),
    #     produto_caf=("produto", "first"),
    #     fator_embalagem=("fator_embalagem", "first"),
    # )

    # df_base = df_base.merge(estoque_caf_resumo, on=chaves_merge, how="left")
    # df_base["estoque_caf_total"] = df_base["estoque_caf_total"].fillna(0)
    # df_base["lote_primeiro_vencer"] = df_base["lote_primeiro_vencer"].fillna(
    #     "SEM LOTE DISPONÍVEL"
    # )
    # df_base["fator_embalagem"] = (
    #     pd.to_numeric(df_base["fator_embalagem"], errors="coerce")
    #     .fillna(1)
    #     .clip(lower=1)
    # )

    df_base["qtd_autorizada_caf"] = df_base.apply(
        lambda r: ajustar_qtd_por_fator_embalagem(
            r["qtd_recomendada_envio"],
            r["fator_embalagem"],
            r["estoque_caf_total"],
        ),
        axis=1,
    ).astype(int)

    df_base["status_atendimento_caf"] = df_base.apply(
        classificar_atendimento_caf, axis=1
    )
    df_base["Pedido analisado por"] = usuario_analisador

    linhas_lotes_fefo = []
    grupos_estoque = df_estoque_caf_disponivel.groupby(
        chaves_merge, sort=False
    ).indices
    for _, item in df_base.iterrows():
        qtd_restante = float(item["qtd_autorizada_caf"])
        if qtd_restante <= 0:
            continue

        posicoes = grupos_estoque.get(tuple(item[c] for c in chaves_merge))
        if posicoes is None:
            continue
        lotes_item = df_estoque_caf_disponivel.iloc[posicoes].sort_values(
            "validade_dt"
        )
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
                "PROGRAMA DE SAÚDE": item.get(
                    "PROGRAMA DE SAÚDE", "Não informado"
                ),
                "lote": lote.get("lote", ""),
                "validade": validade_lote,
                "dias_para_vencer": (
                    (validade_lote - hoje).days
                    if pd.notna(validade_lote)
                    else np.nan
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
                df_estoque_caf_disponivel.loc[idx_lote, "saldo_lote_caf"]
                - qtd_consumida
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
    df_base = df_base.drop(columns=["necessidade_bruta"], errors="ignore")
    # -------------------------------------------------------------------
    # REORDENAÇÃO DE COLUNAS DA PLANILHA FINAL
    # -------------------------------------------------------------------
    colunas_finais = list(df_base.columns)

    # 1. Troca 'estoque' para vir ANTES de 'cm'
    if "estoque" in colunas_finais and "cm" in colunas_finais:
        colunas_finais.remove("estoque")
        idx_cm = colunas_finais.index("cm")
        colunas_finais.insert(idx_cm, "estoque")

    # # 2. Troca 'consumo_medio_caf' para vir ANTES de 'estoque_caf_total'
    # if "consumo_medio_caf" in colunas_finais and "estoque_caf_total" in colunas_finais:
    #     colunas_finais.remove("consumo_medio_caf")
    #     idx_cm_caf = colunas_finais.index("estoque_caf_total")
    #     colunas_finais.insert(idx_estoque_caf, "consumo_medio_caf")

    #2. Troca 'estoque_caf_total' para vir ANTES de 'consumo_medio_caf'
    if "estoque_caf_total" in colunas_finais and "consumo_medio_caf" in colunas_finais:
        colunas_finais.remove("estoque_caf_total")
        idx_cm_caf = colunas_finais.index("consumo_medio_caf")
        colunas_finais.insert(idx_cm_caf, "estoque_caf_total")    

    df_base = df_base[colunas_finais]

    return df_base, df_lotes_fefo, df_estoque_caf_disponivel


# ============================================================
# INTERFACE PRINCIPAL
# ============================================================
st.title("📦 Sistema de Automação para Análise de Pedidos")
st.markdown(
    "Carregue a posição do estoque, os pedidos e as requisições em PDF para processar as análises."
)

X_PROGRAMA_INI, X_QTD_INI = 350, 490  # posições (x) das colunas no PDF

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
    if str(st.session_state.get("logged_in_registro", "")).startswith("ADM"):
        with st.expander("🔧 Calibração da leitura do PDF (ADM)"):
            X_PROGRAMA_INI = st.number_input(
                "Início da coluna Programa (x)", 0, 2000, 350, step=5
            )
            X_QTD_INI = st.number_input(
                "Início da coluna Quantidade (x)", 0, 2000, 490, step=5
            )
    st.markdown("---")
    st.markdown(
        f"**Usuário:** {st.session_state.get('logged_in_user', 'Desconhecido')}"
    )
    st.markdown(
        f"**Registro:** {st.session_state.get('logged_in_registro', '-')}"
    )
    if st.button("Sair"):
        registrar_evento(                                    #registro novo em 03/11/2026
            "LOGOUT",
            identificador=st.session_state.get("logged_in_id", ""),
            nome=st.session_state.get("logged_in_user", ""),
            registro=st.session_state.get("logged_in_registro", ""),
        )
        st.session_state.clear()
        st.rerun()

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

if st.button("🚀 Processar Pedidos", width="stretch", type="primary"):
    tempo_inicio = time.time()

    if not file_estoque:
        st.warning("⚠️ Faça o upload do Estoque da CAF.")
    elif not files_pedidos:
        st.warning("⚠️ Faça o upload de pelo menos uma planilha de pedido.")
    else:
        try:
            with st.spinner("Processando pedidos e dados FEFO..."):
                hoje = pd.Timestamp.today().normalize()
                usuario_analisador = st.session_state.get(
                    "logged_in_user", "Desconhecido"
                )

                tempos = {}
                _t = time.time()
                df_pdf = (
                    extrair_pdfs_cacheado(
                        tuple((arq.name, arq.getvalue()) for arq in files_requisicao_pdf),
                        X_PROGRAMA_INI,
                        X_QTD_INI,
                    )
                    if files_requisicao_pdf
                    else pd.DataFrame()
                )
                tempos["Leitura dos PDFs"] = time.time() - _t

                # TRAVA DE SEGURANÇA: PDF enviado mas nenhum item lido.
                # Sem isso o sistema analisaria TODOS os itens da planilha,
                # ignorando o que foi realmente requisitado.
                if files_requisicao_pdf and df_pdf.empty:
                    st.error(
                        "❌ Nenhum item foi lido dos PDFs de requisição. "
                        "O processamento foi interrompido para não gerar um relatório "
                        "com itens que não foram solicitados."
                    )
                    with st.expander("🔍 Diagnóstico da leitura do PDF (envie isto ao suporte)"):
                        st.code(diagnostico_pdf(files_requisicao_pdf))
                    registrar_evento(
                        "ERRO_PDF_VAZIO",
                        identificador=st.session_state.get("logged_in_id", ""),
                        nome=st.session_state.get("logged_in_user", ""),
                        registro=st.session_state.get("logged_in_registro", ""),
                        detalhes=f"{len(files_requisicao_pdf)} PDF(s) sem itens legíveis",
                    )
                    st.stop()
                _t = time.time()
                df_estoque_caf = ler_arquivo_seguro(
                    file_estoque, file_estoque.name
                )
                tempos["Leitura do estoque CAF"] = time.time() - _t
                _t = time.time()

                if df_estoque_caf is None:
                    st.stop()

                df_estoque_caf = padronizar_colunas(df_estoque_caf)
                coluna_saldo_lote = (
                    "quantidade"
                    if "quantidade" in df_estoque_caf.columns
                    else "quantidade_estoque_lote"
                )
                df_estoque_caf["saldo_lote_caf"] = numero_br_para_float(
                    df_estoque_caf[coluna_saldo_lote]
                )
                df_estoque_caf["validade_dt"] = pd.to_datetime(
                    df_estoque_caf.get("validade", pd.NaT),
                    dayfirst=True,
                    errors="coerce",
                )
                if "fator_embalagem" not in df_estoque_caf.columns:
                    df_estoque_caf["fator_embalagem"] = 1
                df_estoque_caf["fator_embalagem"] = (
                    pd.to_numeric(
                        df_estoque_caf["fator_embalagem"], errors="coerce"
                    )
                    .fillna(1)
                    .clip(lower=1)
                )

                data_minima_validade = hoje + pd.Timedelta(
                    days=DIAS_MINIMOS_VALIDADE
                )
                df_estoque_caf_valido = df_estoque_caf[
                    (df_estoque_caf["saldo_lote_caf"] > 0)
                    & (df_estoque_caf["validade_dt"].notna())
                    & (df_estoque_caf["validade_dt"] >= data_minima_validade)
                ].copy()

                pallets_para_excluir = [
                    2026,
                    9071,
                    9072,
                    9075,
                    1592,
                    1498,
                    4040,
                ]
                if "palete" in df_estoque_caf_valido.columns:
                    df_estoque_caf_valido = df_estoque_caf_valido[
                        ~df_estoque_caf_valido["palete"]
                        .astype(str)
                        .isin([str(p) for p in pallets_para_excluir])
                    ].copy()

                df_estoque_caf_disponivel = df_estoque_caf_valido.copy()
                tempos["Preparo do estoque"] = time.time() - _t
                resultados_categorias = {}
                todas_lotes_fefo = []
                arquivos_mapeados = {}

                nao_reconhecidos = []
                for file_pedido in files_pedidos:
                    nome = normalizar_texto(file_pedido.name)
                    reconhecido = False
                    for cat, keywords in CATEGORIAS_KEYWORDS.items():
                        if any(kw in nome for kw in keywords):
                            if cat in arquivos_mapeados:
                                st.warning(
                                    f"⚠️ Mais de uma planilha para '{cat}': "
                                    f"'{arquivos_mapeados[cat].name}' foi substituída por "
                                    f"'{file_pedido.name}'. Envie apenas uma por categoria."
                                )
                            arquivos_mapeados[cat] = file_pedido
                            reconhecido = True
                            break
                    if not reconhecido:
                        nao_reconhecidos.append(file_pedido.name)

                if nao_reconhecidos:
                    st.warning(
                        "⚠️ Planilha(s) ignorada(s) por nome não reconhecido: "
                        + ", ".join(nao_reconhecidos)
                        + ". O nome deve conter 'saude mental', 'mmh' ou 'medicamento'."
                    )
                if not arquivos_mapeados:
                    st.error(
                        "❌ Nenhuma planilha de pedido foi reconhecida pelo nome do arquivo."
                    )
                    st.stop()

                for categoria in ORDEM_PROCESSAMENTO:
                    if categoria in arquivos_mapeados:
                        file_pedido = arquivos_mapeados[categoria]
                        df_pedido_bruto = ler_arquivo_seguro(
                            file_pedido, file_pedido.name
                        )

                        if df_pedido_bruto is None:
                            continue

                        _t = time.time()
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
                        )
                        tempos[f"Análise {categoria}"] = time.time() - _t

                        if df_base_cat is not None:
                            if (
                                not df_pdf.empty
                                and "codigo_produto" in df_base_cat.columns
                            ):
                                df_base_cat["codigo_limpo"] = (
                                    df_base_cat["codigo_produto"]
                                    .astype(str)
                                    .str.strip()
                                )
                                df_pdf["codigo_limpo"] = (
                                    df_pdf["codigo_produto"].astype(str).str.strip()
                                )

                                cols_para_merge = [
                                    "codigo_limpo",
                                    "qtd_solicitada_pdf",
                                    "ordem_pdf",
                                ]
                                if "PROGRAMA DE SAÚDE" in df_pdf.columns:
                                    cols_para_merge.append("PROGRAMA DE SAÚDE")

                                df_base_cat = df_base_cat.merge(
                                    df_pdf[cols_para_merge],
                                    on="codigo_limpo",
                                    how="left",
                                    suffixes=("", "_pdf"),
                                )

                                # 1. TRATA PRIMEIRO OS DADOS VINDO DO PDF
                                df_base_cat["qtd_solicitada_pdf"] = (
                                    df_base_cat["qtd_solicitada_pdf"]
                                    .fillna(0)
                                    .astype(int)
                                )

                                if "PROGRAMA DE SAÚDE_pdf" in df_base_cat.columns:
                                    df_base_cat["PROGRAMA DE SAÚDE"] = df_base_cat[
                                        "PROGRAMA DE SAÚDE_pdf"
                                    ].combine_first(
                                        df_base_cat["PROGRAMA DE SAÚDE"]
                                    )
                                    df_base_cat.drop(
                                        columns=["PROGRAMA DE SAÚDE_pdf"],
                                        inplace=True,
                                    )

                                # 2. REGRA ESPECIAL: CM == 0 E ESTOQUE == 0
                                mask_sem_historico = (df_base_cat["cm"] == 0) & (
                                    df_base_cat["estoque"] == 0
                                )

                                # Atualiza a quantidade recomendada com a solicitada no PDF
                                df_base_cat.loc[
                                    mask_sem_historico, "qtd_recomendada_envio"
                                ] = df_base_cat.loc[
                                    mask_sem_historico, "qtd_solicitada_pdf"
                                ]

                                # Atualiza o texto da recomendação
                                df_base_cat.loc[
                                    mask_sem_historico, "recomendacao_unidade"
                                ] = "ENVIAR - ATENDIMENTO POR ESTOQUE LOGÍSTICO"

                                # Recalcula a quantidade autorizada e status da CAF
                                df_base_cat["qtd_autorizada_caf"] = (
                                    df_base_cat.apply(
                                        lambda r: ajustar_qtd_por_fator_embalagem(
                                            r["qtd_recomendada_envio"],
                                            r["fator_embalagem"],
                                            r["estoque_caf_total"],
                                        ),
                                        axis=1,
                                    ).astype(int)
                                )

                                df_base_cat["status_atendimento_caf"] = (
                                    df_base_cat.apply(
                                        classificar_atendimento_caf, axis=1
                                    )
                                )

                                # 3. FILTRA APENAS OS ITENS SOLICITADOS NO PDF
                                df_base_cat.drop(
                                    columns=["codigo_limpo"], inplace=True
                                )
                                df_base_cat = df_base_cat[
                                    df_base_cat["qtd_solicitada_pdf"] > 0
                                ].copy()
                                df_base_cat = df_base_cat.sort_values(
                                    "ordem_pdf", na_position="last"
                                )

                            resultados_categorias[categoria] = df_base_cat
                            if not df_lotes_cat.empty:
                                df_lotes_cat["categoria"] = categoria
                                todas_lotes_fefo.append(df_lotes_cat)

                tempo_execucao = time.time() - tempo_inicio

                st.session_state["resultados_categorias"] = resultados_categorias
                st.session_state["df_lotes_fefo_total"] = (
                    pd.concat(todas_lotes_fefo, ignore_index=True)
                    if todas_lotes_fefo
                    else pd.DataFrame()
                )
                st.session_state["tempo_execucao"] = tempo_execucao
                # None => sem PDF: a tela usa o total do consolidado
                st.session_state["total_itens_pdf"] = (
                    len(df_pdf) if not df_pdf.empty else None
                )

                # Itens da requisição (PDF) que não existem em nenhuma planilha
                if not df_pdf.empty:
                    cods_encontrados = set()
                    for _df in resultados_categorias.values():
                        if "codigo_produto" in _df.columns:
                            cods_encontrados |= set(
                                _df["codigo_produto"].astype(str).str.strip()
                            )
                    _cods_pdf = df_pdf["codigo_produto"].astype(str).str.strip()
                    st.session_state["itens_pdf_nao_encontrados"] = df_pdf.loc[
                        ~_cods_pdf.isin(cods_encontrados),
                        ["codigo_produto", "produto_pdf", "PROGRAMA DE SAÚDE", "qtd_solicitada_pdf"],
                    ].reset_index(drop=True)
                else:
                    st.session_state["itens_pdf_nao_encontrados"] = pd.DataFrame()

                _t = time.time()
                if resultados_categorias:
                    st.session_state["excel_bytes"] = gerar_excel_completo(
                        resultados_categorias,
                        st.session_state["df_lotes_fefo_total"],
                    ).getvalue()
                else:
                    st.session_state.pop("excel_bytes", None)
                tempos["Geração do Excel"] = time.time() - _t
                            # ↓↓↓ ADICIONAR ↓↓↓
                _t = time.time()
                registrar_evento(
                    "PROCESSAMENTO",
                    identificador=st.session_state.get("logged_in_id", ""),
                    nome=st.session_state.get("logged_in_user", ""),
                    registro=st.session_state.get("logged_in_registro", ""),
                    detalhes=(
                        f"{len(files_pedidos)} planilha(s) de pedido; "
                        f"{len(files_requisicao_pdf or [])} PDF(s); "
                        f"{tempo_execucao:.1f}s"
                    ),
                )

                tempos["Gravação do log (Google Sheets)"] = time.time() - _t
                st.session_state["tempos_etapas"] = tempos
                st.success("✅ Processamento concluído!")
        except Exception as e:
            registrar_evento(
                "ERRO_PROCESSAMENTO",
                identificador=st.session_state.get("logged_in_id", ""),
                nome=st.session_state.get("logged_in_user", ""),
                registro=st.session_state.get("logged_in_registro", ""),
                detalhes=f"{type(e).__name__}: {str(e)[:200]}",
            )
            st.error(
                "❌ Ocorreu um erro ao processar os arquivos. Confira se as planilhas "
                "e o estoque estão no formato padrão e tente novamente. "
                f"Detalhe técnico: {type(e).__name__}: {e}"
            )

# ============================================================
# MEDIÇÃO DE EFICIÊNCIA, EXPORTAÇÃO EXCEL E PDF SEPARADO
# ============================================================
if "resultados_categorias" in st.session_state and st.session_state[
    "resultados_categorias"
]:
    resultados = st.session_state["resultados_categorias"]
    df_lotes_fefo_total = st.session_state.get(
        "df_lotes_fefo_total", pd.DataFrame()
    )
    tempo_exec = st.session_state.get("tempo_execucao", 0.0)

    df_consolidado = pd.concat(resultados.values(), ignore_index=True)
    if df_consolidado.empty:
        st.warning(
            "⚠️ Nenhum item das planilhas coincide com os itens dos PDFs de requisição. "
            "Verifique se os PDFs e as planilhas são do mesmo pedido."
        )
        st.stop()
    if "ordem_pdf" in df_consolidado.columns:
        df_consolidado = df_consolidado.sort_values(
            "ordem_pdf", na_position="last"
        )

    # Contagem total considerando PDF ou consolidado
    total_itens_analisados = (
        st.session_state.get("total_itens_pdf") or len(df_consolidado)
    )

    st.markdown("---")
    st.subheader("⚡ Eficiência do Processamento")
    m_col1, m_col2, m_col3, m_col4 = st.columns(4)
    with m_col1:
        st.metric("Tempo de Processamento", f"{tempo_exec:.2f} s")
    with m_col2:
        st.metric("Total Itens Analisados", total_itens_analisados)
    with m_col3:
        qtd_atendida = len(
            df_consolidado[
                df_consolidado["status_atendimento_caf"]
                .astype(str)
                .str.startswith("ATENDER")
            ]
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
    nao_enc = st.session_state.get("itens_pdf_nao_encontrados")
    if nao_enc is not None and not nao_enc.empty:
        st.warning(
            f"⚠️ {len(nao_enc)} item(ns) da requisição em PDF NÃO foram encontrados "
            "em nenhuma planilha de pedido e ficaram FORA da análise:"
        )
        st.dataframe(nao_enc, width="stretch")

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
            excel_bytes = gerar_excel_completo(
                resultados, df_lotes_fefo_total
            ).getvalue()
        st.download_button(
            label="📊 Baixar Relatório Completo (Excel)",
            data=excel_bytes,
            file_name="Analise_Pedidos_CAF_Completo.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )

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
        unidade_nome = df_consolidado.get(
            "unidade", pd.Series(["Unidade Geral"])
        ).iloc[0]
        analista_nome = st.session_state.get("logged_in_user", "Farmacêutico")

        if categoria_selecionada == "Consolidado (Todos)":
            df_pdf_target = df_consolidado
            nome_cat_titulo = "Consolidado"
        else:
            df_pdf_target = resultados[categoria_selecionada]
            nome_cat_titulo = categoria_selecionada

        pdf_bytes = gerar_pdf_atendimento(
            df_resultado=df_pdf_target,
            nome_unidade=unidade_nome,
            num_requisicao=num_req_pdf,
            usuario_analista=analista_nome,
            titulo_cat=nome_cat_titulo,
        )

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
        )
