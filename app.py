import streamlit as st
import pandas as pd
import numpy as np
import io
import re
import unicodedata
import time
import pdfplumber

# ============================================================
# CONFIGURAÇÕES DA PÁGINA
# ============================================================
st.set_page_config(
    page_title="Automação CAF - Análise de Pedidos",
    page_icon="📦",
    layout="wide"
)

# ============================================================
# ESTILO E DESIGN DE FUNDO (FARMÁCIA / ALMOXARIFADO)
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
    unsafe_allow_html=True
)

# ============================================================
# AUTENTICAÇÃO INDIVIDUAL / AUDITORIA
# ============================================================
USUARIOS = {
    "16805": {
        "nome": "Gabrielle Moura",
        "registro": "CRF: 16805",
    },
    "4159": {
        "nome": "Cláudia Galvão",
        "registro": "CRF: 4159",
    },
    "9559": {
        "nome": "Andreza Ferreira",
        "registro": "CRF: 9559",
    },
    "180681": {
        "nome": "Cristiano Amorim",
        "registro": "ADM: 180681",
    },
}


def check_password():
    """Autenticação individual usando Secrets e registra o usuário da sessão."""
    try:
        senhas = st.secrets["usuarios"]
    except Exception:
        st.error("⚠️ As senhas individuais não foram configuradas no Streamlit Secrets.")
        st.info(
            "Em Settings → Secrets, crie a seção [usuarios] e cadastre uma senha "
            "para cada CRF/ADM."
        )
        return False

    def password_entered():
        identificador = st.session_state.get("login_usuario", "").strip()
        senha = st.session_state.get("login_senha", "")

        if identificador not in USUARIOS:
            st.session_state["password_correct"] = False
            return

        try:
            senha_correta = str(senhas[identificador])
        except Exception:
            st.session_state["password_correct"] = False
            return

        if senha == senha_correta:
            dados_usuario = USUARIOS[identificador]

            st.session_state["password_correct"] = True
            st.session_state["logged_in_user"] = dados_usuario["nome"]
            st.session_state["logged_in_registro"] = dados_usuario["registro"]
            st.session_state["logged_in_id"] = identificador

            st.session_state.pop("login_senha", None)
        else:
            st.session_state["password_correct"] = False

    if not st.session_state.get("password_correct", False):
        st.markdown("<br><br>", unsafe_allow_html=True)

        st.markdown(
            "<h1 style='text-align: center; color: #1e293b;'>"
            "💊 FarmaHub | Gestão CAF"
            "</h1>",
            unsafe_allow_html=True,
        )

        st.markdown(
            "<p style='text-align: center; color: #64748b;'>"
            "Automação de Pedidos e Controle Inteligente"
            "</p>",
            unsafe_allow_html=True,
        )

        col1, col2, col3 = st.columns([1, 1.5, 1])

        with col2:
            st.text_input(
                "CRF / ADM",
                key="login_usuario",
            )

            st.text_input(
                "Senha",
                type="password",
                on_change=password_entered,
                key="login_senha",
            )

            st.button(
                "Entrar",
                on_click=password_entered,
                use_container_width=True,
                type="primary",
            )

            if st.session_state.get("password_correct") is False:
                st.error("😕 CRF/ADM ou senha incorretos.")

        return False

    return True


if not check_password():
    st.stop()

# ============================================================
# TERMOS DE USO E SEGURANÇA (LGPD)
# ============================================================
st.sidebar.title("🔒 Segurança & Termos")

with st.sidebar.expander("Termos de Uso e LGPD"):
    st.markdown(
        """
        **Uso Restrito:** Sistema exclusivo para profissionais autorizados da CAF.

        **Privacidade (LGPD):** Esta aplicação não coleta dados pessoais de pacientes.
        As planilhas e arquivos inseridos são processados apenas temporariamente durante a sessão.

        **Responsabilidade:** Os cálculos de envio e FEFO são de suporte à decisão,
        cabendo a validação técnica ao farmacêutico.

        **Auditoria:** Cada recomendação exportada identifica o profissional que realizou
        o login e executou a análise.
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
# FUNÇÕES DE PROCESSAMENTO DE DADOS
# ============================================================
@st.cache_data(show_spinner=False)
def ler_arquivo_seguro(file_obj, filename):
    try:
        if filename.endswith((".xls", ".xlsx")):
            return pd.read_excel(file_obj)
        else:
            try:
                file_obj.seek(0)
                return pd.read_csv(file_obj, sep=";", encoding="utf-8")
            except UnicodeDecodeError:
                file_obj.seek(0)
                return pd.read_csv(file_obj, sep=";", encoding="latin-1")
    except Exception as e:
        st.error(f"Erro ao ler o arquivo {filename}: {e}")
        return None


def extrair_dados_pdf_multiplos(files_pdf):
    """Extrai os dados de uma lista de Requisições em PDF por coordenadas."""
    dados_processados = []

    for file_pdf in files_pdf:
        with pdfplumber.open(file_pdf) as pdf:
            for pagina in pdf.pages:
                words = pagina.extract_words()

                linhas_dict = {}
                for w in words:
                    top_key = round(w['top'] / 3) * 3
                    if top_key not in linhas_dict:
                        linhas_dict[top_key] = []
                    linhas_dict[top_key].append(w)

                for top in sorted(linhas_dict.keys()):
                    linha_words = sorted(linhas_dict[top], key=lambda x: x['x0'])
                    texto_linha = " ".join([w['text'] for w in linha_words])

                    if "Justificativa:" in texto_linha or "Página" in texto_linha or ("Produto" in texto_linha and "Programa" in texto_linha):
                        continue

                    col_produto, col_programa, col_quantidade = [], [], []

                    for w in linha_words:
                        x = w['x0']
                        if x < 350:
                            col_produto.append(w['text'])
                        elif 350 <= x < 490:
                            col_programa.append(w['text'])
                        else:
                            col_quantidade.append(w['text'])

                    txt_prod = " ".join(col_produto).strip()
                    txt_prog = " ".join(col_programa).strip()
                    txt_qtd = " ".join(col_quantidade).strip()

                    match_cod = re.match(r'^(\d+)\s*[-*]*\s*(.*)', txt_prod)
                    if match_cod and txt_qtd:
                        codigo = match_cod.group(1)
                        nome_produto = match_cod.group(2).strip()

                        try:
                            qtd_requisicao = int(txt_qtd.replace(".", "").replace(",", ""))
                        except ValueError:
                            qtd_requisicao = 0

                        dados_processados.append({
                            "codigo_produto": codigo,
                            "produto_pdf": nome_produto,
                            "PROGRAMA DE SAÚDE": txt_prog,
                            "qtd_solicitada_pdf": qtd_requisicao
                        })

    if not dados_processados:
        return pd.DataFrame()

    df_pdf_concat = pd.DataFrame(dados_processados)
    
    df_pdf_agrupado = df_pdf_concat.groupby("codigo_produto", as_index=False).agg({
        "produto_pdf": "first",
        "PROGRAMA DE SAÚDE": "first",
        "qtd_solicitada_pdf": "sum"
    })

    return df_pdf_agrupado


def normalizar_texto(texto):
    texto = unicodedata.normalize("NFKD", str(texto))
    texto = texto.encode("ascii", "ignore").decode("utf-8")
    return texto.lower()


def padronizar_colunas(df):
    df = df.copy()
    df.columns = (
        df.columns.astype(str)
        .str.strip()
        .str.lower()
        .str.replace(" ", "_", regex=False)
    )
    df = df.loc[:, ~df.columns.str.contains("^unnamed", case=False)]
    return df


def numero_br_para_float(serie):
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce").fillna(0).clip(lower=0)

    return pd.to_numeric(
        serie.astype(str)
        .str.strip()
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False),
        errors="coerce",
    ).fillna(0).clip(lower=0)


def limpar_texto_chave(valor):
    if pd.isna(valor):
        return ""

    valor = str(valor).strip().upper()
    valor = unicodedata.normalize("NFKD", valor)
    valor = valor.encode("ascii", "ignore").decode("utf-8")
    valor = re.sub(r"\s+", " ", valor)
    return valor


def limpar_codigo_produto(valor):
    if pd.isna(valor):
        return ""

    valor = str(valor).strip()
    valor = re.sub(r"\.0$", "", valor)
    valor = re.sub(r"\D", "", valor)
    return valor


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
        chave = limpar_texto_chave(coluna).replace(" ", "_")
        if chave in {
            "PROGRAMA_DE_SAUDE",
            "PROGRAMA_SAUDE",
            "PROGRAMA",
        }:
            return coluna

    return None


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
        return 0, "NÃO ENVIAR - SEM CONSUMO HISTÓRICO"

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

    if coluna_programa:
        df["PROGRAMA DE SAÚDE"] = (
            df[coluna_programa]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace("", "Não informado")
        )
    else:
        df["PROGRAMA DE SAÚDE"] = "Não informado"

    df["cm"] = numero_br_para_float(df["cm"])
    df["estoque"] = numero_br_para_float(df["estoque"])
    df["demanda_nao_atendida"] = numero_br_para_float(df["demanda_nao_atendida"])

    # Agrupamento estrito sem PROGRAMA DE SAÚDE para evitar duplicidades no resultado final
    chaves_agrupamento = [
        "unidade",
        "tipo_produto",
        "produto",
    ]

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
        **({"PROGRAMA DE SAÚDE": ("PROGRAMA DE SAÚDE", "first")} if "PROGRAMA DE SAÚDE" in df.columns else {})
    )

    fator_alvo = DIAS_ALVO / DIAS_MES

    df_base["estoque_alvo"] = df_base["cm"] * fator_alvo

    # Cálculo da necessidade bruta interna
    df_base["necessidade_bruta"] = (
        df_base["estoque_alvo"]
        + df_base["demanda_nao_atendida"]
        - df_base["estoque"]
    )

    df_base["cobertura_dias"] = np.where(
        df_base["cm"] > 0,
        (df_base["estoque"] / df_base["cm"]) * DIAS_MES,
        0,
    )

    df_base[
        ["qtd_recomendada_envio", "recomendacao_unidade"]
    ] = df_base.apply(
        lambda r: calcular_recomendacao_e_qtd(
            r,
            DIAS_ALVO,
            LIMITE_EXCESSO_DIAS,
        ),
        axis=1,
        result_type="expand",
    )

    df_base["tipo_produto_chave"] = df_base["tipo_produto"].apply(
        limpar_texto_chave
    )

    df_estoque_caf_disponivel["tipo_produto_chave"] = (
        df_estoque_caf_disponivel["tipo_produto"].apply(limpar_texto_chave)
    )

    if (
        "codigo_produto" in df_base.columns
        and "codigo_produto" in df_estoque_caf_disponivel.columns
    ):
        df_base["codigo_produto_chave"] = df_base["codigo_produto"].apply(
            limpar_codigo_produto
        )

        df_estoque_caf_disponivel["codigo_produto_chave"] = (
            df_estoque_caf_disponivel["codigo_produto"].apply(
                limpar_codigo_produto
            )
        )

        mask_base = df_base["codigo_produto_chave"] == ""
        df_base.loc[mask_base, "codigo_produto_chave"] = df_base.loc[
            mask_base, "produto"
        ].apply(limpar_texto_chave)

        mask_caf = df_estoque_caf_disponivel["codigo_produto_chave"] == ""
        df_estoque_caf_disponivel.loc[
            mask_caf, "codigo_produto_chave"
        ] = df_estoque_caf_disponivel.loc[
            mask_caf, "produto"
        ].apply(limpar_texto_chave)

        chaves_merge = ["tipo_produto_chave", "codigo_produto_chave"]

    else:
        df_base["produto_chave"] = df_base["produto"].apply(
            limpar_texto_chave
        )

        df_estoque_caf_disponivel["produto_chave"] = (
            df_estoque_caf_disponivel["produto"].apply(limpar_texto_chave)
        )

        chaves_merge = ["tipo_produto_chave", "produto_chave"]

    df_estoque_caf_disponivel = df_estoque_caf_disponivel.sort_values(
        chaves_merge + ["validade_dt"]
    )

    estoque_caf_resumo = df_estoque_caf_disponivel.groupby(
        chaves_merge, as_index=False
    ).agg(
        estoque_caf_total=("saldo_lote_caf", "sum"),
        lote_primeiro_vencer=("lote", "first"),
        validade_primeiro_vencer=("validade_dt", "first"),
        produto_caf=("produto", "first"),
        fator_embalagem=("fator_embalagem", "first"),
    )

    df_base = df_base.merge(
        estoque_caf_resumo,
        on=chaves_merge,
        how="left",
    )

    df_base["estoque_caf_total"] = df_base["estoque_caf_total"].fillna(0)

    df_base["lote_primeiro_vencer"] = df_base[
        "lote_primeiro_vencer"
    ].fillna("SEM LOTE DISPONÍVEL")

    df_base["fator_embalagem"] = (
        pd.to_numeric(df_base["fator_embalagem"], errors="coerce")
        .fillna(1)
        .clip(lower=1)
    )

    df_base["qtd_autorizada_caf"] = df_base.apply(
        lambda r: ajustar_qtd_por_fator_embalagem(
            r["qtd_recomendada_envio"],
            r["fator_embalagem"],
            r["estoque_caf_total"],
        ),
        axis=1,
    ).astype(int)

    df_base["status_atendimento_caf"] = df_base.apply(
        classificar_atendimento_caf,
        axis=1,
    )

    df_base["Pedido analisado por"] = usuario_analisador

    linhas_lotes_fefo = []

    for _, item in df_base.iterrows():
        qtd_restante = float(item["qtd_autorizada_caf"])

        if qtd_restante <= 0:
            continue

        filtro = pd.Series(
            True,
            index=df_estoque_caf_disponivel.index,
        )

        for chave in chaves_merge:
            filtro &= (
                df_estoque_caf_disponivel[chave] == item[chave]
            )

        lotes_item = df_estoque_caf_disponivel[filtro].sort_values(
            "validade_dt"
        )

        for idx_lote, lote in lotes_item.iterrows():
            if qtd_restante <= 0:
                break

            saldo_lote = float(lote["saldo_lote_caf"])

            qtd_separar = int(
                np.floor(
                    min(
                        qtd_restante,
                        saldo_lote,
                    )
                )
            )

            if qtd_separar <= 0:
                continue

            validade_lote = lote.get("validade_dt", pd.NaT)

            linhas_lotes_fefo.append(
                {
                    "unidade_solicitante": item.get("unidade", ""),
                    "tipo_produto": item.get("tipo_produto", ""),
                    "codigo_produto": item.get(
                        "codigo_produto",
                        lote.get("codigo_produto", ""),
                    ),
                    "produto": item.get(
                        "produto",
                        lote.get("produto", ""),
                    ),
                    "PROGRAMA DE SAÚDE": item.get(
                        "PROGRAMA DE SAÚDE",
                        "Não informado",
                    ),
                    "lote": lote.get("lote", ""),
                    "validade": validade_lote,
                    "dias_para_vencer": (
                        (validade_lote - hoje).days
                        if pd.notna(validade_lote)
                        else np.nan
                    ),
                    "saldo_lote_caf": saldo_lote,
                    "fator_embalagem": item.get(
                        "fator_embalagem",
                        1,
                    ),
                    "qtd_separar_lote": qtd_separar,
                    "qtd_recomendada_envio": item.get(
                        "qtd_recomendada_envio",
                        0,
                    ),
                    "qtd_autorizada_caf": item.get(
                        "qtd_autorizada_caf",
                        0,
                    ),
                    "Pedido analisado por": usuario_analisador,
                    "_idx_lote_estoque": idx_lote,
                }
            )

            qtd_restante -= qtd_separar

    df_lotes_fefo = pd.DataFrame(linhas_lotes_fefo)

    if not df_lotes_fefo.empty:
        consumo_por_idx = df_lotes_fefo.groupby(
            "_idx_lote_estoque"
        )["qtd_separar_lote"].sum()

        for idx_lote, qtd_consumida in consumo_por_idx.items():
            novo_saldo = (
                df_estoque_caf_disponivel.loc[
                    idx_lote,
                    "saldo_lote_caf",
                ]
                - qtd_consumida
            )

            df_estoque_caf_disponivel.loc[
                idx_lote,
                "saldo_lote_caf",
            ] = max(0.0, novo_saldo)

        df_lotes_fefo = df_lotes_fefo.drop(
            columns=["_idx_lote_estoque"]
        )

        df_lotes_fefo["validade"] = pd.to_datetime(
            df_lotes_fefo["validade"],
            errors="coerce",
        ).dt.strftime("%d/%m/%Y")

    df_base["validade_primeiro_vencer"] = pd.to_datetime(
        df_base["validade_primeiro_vencer"],
        errors="coerce",
    ).dt.strftime("%d/%m/%Y")

    # Remoção explícita da coluna necessidade_bruta da exportação final
    df_base = df_base.drop(columns=["necessidade_bruta"], errors="ignore")

    return (
        df_base,
        df_lotes_fefo,
        df_estoque_caf_disponivel,
    )


# ============================================================
# INTERFACE PRINCIPAL DO STREAMLIT
# ============================================================
st.title("📦 Sistema de Automação para Análise de Pedidos")
st.markdown(
    "Bem-vindo(a)! Faça o upload do estoque, das planilhas de pedido e das requisições em PDF "
    "para gerar a recomendação de envios automaticamente."
)

with st.sidebar:
    st.header("⚙️ Configurações")

    st.markdown("Ajuste os parâmetros de cálculo:")

    DIAS_ALVO = st.number_input(
        "Dias Alvo de Estoque (Cobertura)",
        min_value=15,
        max_value=90,
        value=60,  # Valor padrão fixado para 60 dias
        step=5,
    )

    LIMITE_EXCESSO_DIAS = st.number_input(
        "Limite Excesso de Estoque (Dias)",
        min_value=30,
        max_value=120,
        value=60,
        step=5,
    )

    DIAS_MINIMOS_VALIDADE = st.number_input(
        "Dias Mínimos de Validade CAF",
        min_value=0,
        max_value=180,
        value=0,
        step=15,
    )

    st.markdown("---")

    st.markdown(
        f"**Usuário:** "
        f"{st.session_state.get('logged_in_user', 'Desconhecido')}"
    )

    st.markdown(
        f"**Registro:** "
        f"{st.session_state.get('logged_in_registro', '-')}"
    )

    if st.button("Sair"):
        st.session_state.clear()
        st.rerun()


col1, col2, col3 = st.columns(3)

with col1:
    st.subheader("1. Estoque Logístico (CAF)")
    file_estoque = st.file_uploader(
        "Selecione o estoque CAF (CSV/Excel)",
        type=["csv", "xls", "xlsx"],
        key="upload_estoque"
    )

with col2:
    st.subheader("2. Planilhas de Pedido")
    files_pedidos = st.file_uploader(
        "Selecione as planilhas de pedido",
        type=["csv", "xls", "xlsx"],
        accept_multiple_files=True,
        key="upload_pedidos"
    )

with col3:
    st.subheader("3. Requisição em PDF")
    files_requisicao_pdf = st.file_uploader(
        "Selecione as Requisições (PDF) - MMH / Meds",
        type=["pdf"],
        accept_multiple_files=True,
        key="upload_pdf"
    )


if st.button(
    "🚀 Processar Pedidos",
    use_container_width=True,
    type="primary",
):
    tempo_inicio = time.time()

    if not file_estoque:
        st.warning("⚠️ Por favor, faça o upload da Posição de Estoque Logística (CAF).")

    elif not files_pedidos:
        st.warning("⚠️ Por favor, faça o upload de pelo menos uma planilha de pedido.")

    else:
        with st.spinner("Processando dados, lendo requisições em PDF e cruzando lotes..."):
            hoje = pd.Timestamp.today().normalize()

            usuario_analisador = st.session_state.get(
                "logged_in_user",
                "Desconhecido",
            )

            # 1. Leitura e extração dos PDFs das Requisições
            df_pdf = pd.DataFrame()
            if files_requisicao_pdf:
                df_pdf = extrair_dados_pdf_multiplos(files_requisicao_pdf)
                st.toast(f"📄 {len(files_requisicao_pdf)} arquivo(s) PDF de requisição processado(s)!", icon="✅")

            # 2. Carregar Estoque CAF
            df_estoque_caf = ler_arquivo_seguro(
                file_estoque,
                file_estoque.name,
            )

            if df_estoque_caf is None:
                st.stop()

            df_estoque_caf = padronizar_colunas(df_estoque_caf)

            if (
                "tipo_produto" not in df_estoque_caf.columns
                or "produto" not in df_estoque_caf.columns
            ):
                st.error("A planilha de estoque CAF deve conter 'tipo_produto' e 'produto'.")
                st.stop()

            coluna_saldo_lote = (
                "quantidade"
                if "quantidade" in df_estoque_caf.columns
                else "quantidade_estoque_lote"
            )

            if coluna_saldo_lote not in df_estoque_caf.columns:
                st.error("Não encontrou coluna de quantidade de lote (esperado 'quantidade' ou 'quantidade_estoque_lote').")
                st.stop()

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
                    df_estoque_caf["fator_embalagem"],
                    errors="coerce",
                )
                .fillna(1)
                .clip(lower=1)
            )

            data_minima_validade = hoje + pd.Timedelta(days=DIAS_MINIMOS_VALIDADE)

            df_estoque_caf_valido = df_estoque_caf[
                (df_estoque_caf["saldo_lote_caf"] > 0)
                & (df_estoque_caf["validade_dt"].notna())
                & (df_estoque_caf["validade_dt"] >= data_minima_validade)
            ].copy()

            pallets_para_excluir = [
                2026, 9071, 9072, 9075, 1592, 1498, 4040,
            ]

            if "palete" in df_estoque_caf_valido.columns:
                df_estoque_caf_valido = (
                    df_estoque_caf_valido[
                        ~df_estoque_caf_valido["palete"]
                        .astype(str)
                        .isin([str(p) for p in pallets_para_excluir])
                    ].copy()
                )

            df_estoque_caf_disponivel = df_estoque_caf_valido.copy()

            resultados_categorias = {}
            todas_lotes_fefo = []

            # 3. Identificar categorias nos arquivos enviados
            arquivos_mapeados = {}

            for file_pedido in files_pedidos:
                nome = normalizar_texto(file_pedido.name)

                for cat, keywords in CATEGORIAS_KEYWORDS.items():
                    if any(kw in nome for kw in keywords):
                        arquivos_mapeados[cat] = file_pedido
                        break

            # 4. Processar na ordem
            for categoria in ORDEM_PROCESSAMENTO:
                if categoria in arquivos_mapeados:
                    file_pedido = arquivos_mapeados[categoria]

                    df_pedido_bruto = ler_arquivo_seguro(
                        file_pedido,
                        file_pedido.name,
                    )

                    if df_pedido_bruto is None:
                        continue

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

                    if df_base_cat is not None:
                        # Cruza com a quantidade solicitada e programa de saúde do PDF se existente
                        if not df_pdf.empty and "codigo_produto" in df_base_cat.columns:
                            df_base_cat["codigo_limpo"] = df_base_cat["codigo_produto"].astype(str).str.strip()
                            df_pdf["codigo_limpo"] = df_pdf["codigo_produto"].astype(str).str.strip()

                            cols_para_merge = ["codigo_limpo", "qtd_solicitada_pdf"]
                            if "PROGRAMA DE SAÚDE" in df_pdf.columns:
                                cols_para_merge.append("PROGRAMA DE SAÚDE")

                            df_base_cat = df_base_cat.merge(
                                df_pdf[cols_para_merge],
                                on="codigo_limpo",
                                how="left",
                                suffixes=("", "_pdf")
                            )

                            df_base_cat["qtd_solicitada_pdf"] = df_base_cat["qtd_solicitada_pdf"].fillna(0).astype(int)

                            if "PROGRAMA DE SAÚDE_pdf" in df_base_cat.columns:
                                df_base_cat["PROGRAMA DE SAÚDE"] = df_base_cat["PROGRAMA DE SAÚDE_pdf"].combine_first(df_base_cat["PROGRAMA DE SAÚDE"])
                                df_base_cat.drop(columns=["PROGRAMA DE SAÚDE_pdf"], inplace=True)

                            df_base_cat.drop(columns=["codigo_limpo"], inplace=True)

                            # FILTRAGEM ESTRITA: Manter APENAS os itens solicitados no PDF
                            df_base_cat = df_base_cat[df_base_cat["qtd_solicitada_pdf"] > 0].copy()

                        resultados_categorias[categoria] = df_base_cat

                        if not df_lotes_cat.empty:
                            df_lotes_cat["categoria"] = categoria
                            todas_lotes_fefo.append(df_lotes_cat)

            df_lotes_fefo_total = (
                pd.concat(
                    todas_lotes_fefo,
                    ignore_index=True,
                )
                if todas_lotes_fefo
                else pd.DataFrame()
            )

            # Cálculo de Tempo e Métricas de Eficiência
            tempo_execucao = time.time() - tempo_inicio
            if tempo_execucao <= 0:
                tempo_execucao = 0.1

            total_itens_processados = sum(len(df) for df in resultados_categorias.values())
            
            tempo_manual_segundos = total_itens_processados * 12
            tempo_manual_horas = tempo_manual_segundos / 3600

            ganho_eficiencia = ((tempo_manual_segundos - tempo_execucao) / tempo_manual_segundos * 100) if tempo_manual_segundos > 0 else 100.0
            vezes_mais_rapido = (tempo_manual_segundos / tempo_execucao) if tempo_execucao > 0 else 0

            if not resultados_categorias:
                st.error(
                    "Nenhuma planilha de pedido foi processada com sucesso. "
                    "Verifique os nomes dos arquivos (devem conter 'medicamento', 'mmh' ou 'saude mental')."
                )

            else:
                st.success("✅ Processamento concluído com sucesso!")

                # ============================================================
                # CARDS DE IMPACTO E GANHO DE EFICIÊNCIA (NO TOPO)
                # ============================================================
                st.markdown("### ⚡ Impacto e Ganho de Eficiência")
                col_i1, col_i2, col_i3 = st.columns(3)

                with col_i1:
                    st.metric(
                        label="Tempo Estimado Manual",
                        value=f"~{tempo_manual_horas:.1f} Horas",
                        delta=f"↑ {total_itens_processados} itens analisados",
                        delta_color="off"
                    )

                with col_i2:
                    st.metric(
                        label="Tempo com automação",
                        value=f"{tempo_execucao:.1f} s",
                        delta="↑ Processamento automatizado",
                        delta_color="normal"
                    )

                with col_i3:
                    st.metric(
                        label="Ganho estimado de eficiência",
                        value=f"{ganho_eficiencia:.1f}%",
                        delta=f"↑ ↑ {vezes_mais_rapido:.0f}x mais rápido",
                        delta_color="normal"
                    )

                st.info(
                    f"👤 Análise realizada por: "
                    f"**{usuario_analisador}** "
                    f"({st.session_state.get('logged_in_registro', '-')})"
                )

                st.markdown("---")

                # ============================================================
                # VISUALIZAÇÃO EM ABAS / TABELAS (PRIMEIRO)
                # ============================================================
                abas = st.tabs(
                    list(resultados_categorias.keys())
                    + (
                        ["Separação FEFO"]
                        if not df_lotes_fefo_total.empty
                        else []
                    )
                )

                for idx, (cat, df_cat) in enumerate(resultados_categorias.items()):
                    with abas[idx]:
                        itens_avaliados = len(df_cat)
                        itens_enviar = (df_cat["qtd_recomendada_envio"] > 0).sum()

                        col_m1, col_m2 = st.columns(2)
                        col_m1.metric("Itens Avaliados", itens_avaliados)
                        col_m2.metric("Itens para Envio Recomendado", itens_enviar)

                        colunas_visualizacao = [
                            "unidade",
                            "codigo_produto",
                            "produto",
                            "PROGRAMA DE SAÚDE",
                            "qtd_solicitada_pdf",
                            "cm",
                            "estoque",
                            "qtd_recomendada_envio",
                            "qtd_autorizada_caf",
                            "status_atendimento_caf",
                            "Pedido analisado por",
                        ]

                        colunas_visualizacao = [
                            c for c in colunas_visualizacao if c in df_cat.columns
                        ]

                        st.dataframe(
                            df_cat[colunas_visualizacao],
                            use_container_width=True,
                        )

                if not df_lotes_fefo_total.empty:
                    with abas[-1]:
                        st.metric(
                            "Total de Lotes Separados",
                            len(df_lotes_fefo_total),
                        )
                        st.dataframe(
                            df_lotes_fefo_total,
                            use_container_width=True,
                        )

                st.markdown("---")

                # ============================================================
                # BOTÃO DE DOWNLOAD DO EXCEL (NA PARTE BAIXA DA TELA / APÓS TABELAS)
                # ============================================================
                buffer_excel = io.BytesIO()

                with pd.ExcelWriter(buffer_excel, engine="xlsxwriter") as writer:
                    for cat, df_cat in resultados_categorias.items():
                        colunas_descarte = [c for c in df_cat.columns if c.endswith("_chave")]
                        df_export = df_cat.drop(columns=colunas_descarte, errors="ignore")
                        df_export.to_excel(writer, sheet_name=cat[:31], index=False)

                    if not df_lotes_fefo_total.empty:
                        colunas_descarte_fefo = [c for c in df_lotes_fefo_total.columns if c.endswith("_chave")]
                        df_fefo_export = df_lotes_fefo_total.drop(columns=colunas_descarte_fefo, errors="ignore")
                        df_fefo_export.to_excel(writer, sheet_name="Separacao_Lotes_FEFO", index=False)

                buffer_excel.seek(0)

                st.download_button(
                    label="📥 Baixar Recomendação Final em Excel (.xlsx)",
                    data=buffer_excel,
                    file_name=f"recomendacao_caf_{hoje.strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    type="primary",
                    use_container_width=True
                )
