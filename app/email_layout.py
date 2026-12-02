"""Visual dos emails do Simu OAB.

Todo email sai com a mesma moldura: logo no topo, um cartão branco com o
conteúdo e um rodapé com o link do site. O HTML usa tabelas e estilos
inline porque é o que Gmail, Outlook e apps de celular entendem.

As imagens (logo e a arte de agradecimento) ficam em app/static/email/ e vão
anexadas ao próprio email (Content-ID): aparecem no Gmail sem depender de
outro servidor. As imagens são geradas por scripts/imagens_email/gerar.mjs.

Cada email também tem uma versão em texto puro, para quem não vê HTML.
"""
import base64
import os
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

PASTA_IMAGENS = Path(__file__).resolve().parent / "static" / "email"

# Cores do tema padrão do site (azul da logo).
AZUL = "#2563eb"
AZUL_ESCURO = "#1d4ed8"
TEXTO = "#0f172a"
TEXTO_SUAVE = "#475569"
TEXTO_FRACO = "#94a3b8"
FUNDO = "#f1f5f9"
BORDA = "#e2e8f0"
FONTE = (
    "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Inter,Helvetica,Arial,sans-serif"
)


@dataclass(frozen=True)
class Imagem:
    """Imagem embutida no email, citada no HTML como src="cid:<cid>"."""
    cid: str
    arquivo: str

    @property
    def tipo(self):
        return "jpeg" if self.arquivo.endswith(".jpg") else "png"

    def conteudo(self):
        return (PASTA_IMAGENS / self.arquivo).read_bytes()


LOGO = Imagem("logo-simu-oab", "logo.png")
AGRADECIMENTO = Imagem("agradecimento-simu-oab", "agradecimento.jpg")


@dataclass
class EmailPronto:
    assunto: str
    texto: str
    html: str
    imagens: list = field(default_factory=list)


def url_do_site():
    """Endereço do front (FRONTEND_URL), sem barra no fim; None se faltar."""
    valor = (os.getenv("FRONTEND_URL") or "").strip().rstrip("/")
    return valor or None


# ---------- peças do conteúdo (todas escapam o texto recebido) ----------

def paragrafo(texto, *, cor=TEXTO, tamanho=16, margem="0 0 16px"):
    """Parágrafo; quebras de linha do texto viram <br>."""
    conteudo = "<br>".join(escape(linha) for linha in str(texto).split("\n"))
    return (
        f'<p style="margin:{margem};font-size:{tamanho}px;line-height:1.6;'
        f'color:{cor};">{conteudo}</p>'
    )


def titulo(texto):
    return (
        f'<h1 style="margin:0 0 16px;font-size:22px;line-height:1.3;'
        f'font-weight:700;color:{TEXTO};">{escape(texto)}</h1>'
    )


def botao(url, rotulo):
    """Botão "à prova de Outlook": um link dentro de uma célula colorida."""
    url = escape(url, quote=True)
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:8px 0 24px;"><tr>'
        f'<td style="border-radius:10px;background:{AZUL};">'
        f'<a href="{url}" target="_blank" style="display:inline-block;padding:14px 26px;'
        f'font-family:{FONTE};font-size:16px;font-weight:700;color:#ffffff;'
        f'text-decoration:none;border-radius:10px;">{escape(rotulo)}</a>'
        '</td></tr></table>'
    )


def link_extenso(url):
    """Link escrito por extenso, para quem não consegue clicar no botão."""
    url_html = escape(url, quote=True)
    return (
        f'<p style="margin:0 0 16px;font-size:13px;line-height:1.5;color:{TEXTO_SUAVE};">'
        'Se o botão não funcionar, copie e cole este endereço no navegador:<br>'
        f'<a href="{url_html}" style="color:{AZUL_ESCURO};word-break:break-all;">'
        f'{escape(url)}</a></p>'
    )


def codigo_destaque(codigo):
    """Código num bloco só (sem espaços entre os números: o espaçamento é
    visual), e user-select:all para um toque selecionar o código inteiro
    nos apps que respeitam isso."""
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:4px 0 20px;"><tr>'
        f'<td style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:12px;'
        f'padding:14px 22px;font-family:Menlo,Consolas,monospace;font-size:32px;'
        f'font-weight:700;letter-spacing:8px;color:{AZUL_ESCURO};'
        f'-webkit-user-select:all;user-select:all;">{escape(codigo)}</td>'
        '</tr></table>'
    )


def caixa(texto, *, rotulo=None):
    """Texto livre (ex.: a mensagem de um aluno) numa caixa cinza."""
    topo = ""
    if rotulo:
        topo = (
            f'<p style="margin:0 0 6px;font-size:12px;font-weight:700;'
            f'text-transform:uppercase;letter-spacing:.06em;color:{TEXTO_SUAVE};">'
            f'{escape(rotulo)}</p>'
        )
    conteudo = "<br>".join(escape(linha) for linha in str(texto).split("\n"))
    return (
        f'{topo}<div style="margin:0 0 20px;padding:14px 16px;background:{FUNDO};'
        f'border-left:4px solid {AZUL};border-radius:8px;font-size:15px;'
        f'line-height:1.6;color:{TEXTO};">{conteudo}</div>'
    )


def tabela(linhas, *, rotulo=None):
    """Lista de pares (campo, valor) em duas colunas."""
    topo = ""
    if rotulo:
        topo = (
            f'<p style="margin:8px 0 6px;font-size:12px;font-weight:700;'
            f'text-transform:uppercase;letter-spacing:.06em;color:{TEXTO_SUAVE};">'
            f'{escape(rotulo)}</p>'
        )
    corpo = "".join(
        f'<tr><td style="padding:7px 12px 7px 0;border-bottom:1px solid {BORDA};'
        f'font-size:13px;color:{TEXTO_SUAVE};white-space:nowrap;vertical-align:top;">'
        f'{escape(str(campo))}</td>'
        f'<td style="padding:7px 0;border-bottom:1px solid {BORDA};font-size:14px;'
        f'color:{TEXTO};word-break:break-word;">{escape(str(valor))}</td></tr>'
        for campo, valor in linhas
    )
    return (
        f'{topo}<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'width="100%" style="margin:0 0 20px;border-collapse:collapse;">{corpo}</table>'
    )


def assinatura(nome, cargo="Simu OAB"):
    return (
        f'<p style="margin:24px 0 0;font-size:16px;line-height:1.5;color:{TEXTO};">'
        f'<strong>{escape(nome)}</strong><br>'
        f'<span style="color:{TEXTO_SUAVE};">{escape(cargo)}</span></p>'
    )


# ---------- moldura ----------

def montar(assunto, conteudo_html, texto, *, resumo="", motivo="", destaque=None,
           descadastro=None):
    """Monta o email completo.

    conteudo_html: peças acima (paragrafo, botao...) já em HTML.
    texto: versão em texto puro (recebe o rodapé automaticamente).
    resumo: frase curta que o Gmail mostra ao lado do assunto na lista.
    motivo: por que a pessoa recebeu o email (aparece no rodapé).
    destaque: Imagem grande no topo do cartão (ex.: AGRADECIMENTO).
    descadastro: link para parar de receber avisos (rodapé dos avisos).
    """
    site = url_do_site()
    imagens = [LOGO] + ([destaque] if destaque else [])

    marca = (
        f'<img src="cid:{LOGO.cid}" width="40" height="40" alt="" '
        'style="display:block;border:0;border-radius:10px;">'
    )
    nome = (
        f'<span style="font-size:20px;font-weight:800;letter-spacing:-.01em;'
        f'color:{TEXTO};">Simu OAB</span>'
    )
    if site:
        link_site = escape(site, quote=True)
        marca = f'<a href="{link_site}" target="_blank">{marca}</a>'
        nome = (
            f'<a href="{link_site}" target="_blank" style="text-decoration:none;">{nome}</a>'
        )

    imagem_topo = ""
    if destaque:
        imagem_topo = (
            f'<tr><td style="padding:0;"><img src="cid:{destaque.cid}" width="600" '
            'alt="Muito obrigado pelo seu apoio!" style="display:block;width:100%;'
            'max-width:600px;height:auto;border:0;border-radius:16px 16px 0 0;"></td></tr>'
        )

    rodape = []
    if motivo:
        rodape.append(escape(motivo))
    if descadastro:
        rodape.append(
            "Não quer mais receber avisos? "
            f'<a href="{escape(descadastro, quote=True)}" target="_blank" '
            f'style="color:{TEXTO_SUAVE};">Parar de receber</a>'
        )
    rodape.append("Simu OAB · simulados gratuitos do Exame de Ordem")
    if site:
        link_site = escape(site, quote=True)
        endereco = escape(site.split("://", 1)[-1])
        rodape.append(
            f'<a href="{link_site}" target="_blank" style="color:{TEXTO_SUAVE};">'
            f'{endereco}</a>'
        )
    rodape_html = "<br>".join(rodape)

    html = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{escape(assunto)}</title>
</head>
<body style="margin:0;padding:0;background:{FUNDO};-webkit-text-size-adjust:100%;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{FUNDO};">{escape(resumo)}&#8203;</div>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background:{FUNDO};">
<tr><td align="center" style="padding:28px 12px;font-family:{FONTE};">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;">
<tr><td style="padding:0 4px 18px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td style="padding-right:12px;vertical-align:middle;">{marca}</td>
<td style="vertical-align:middle;font-family:{FONTE};">{nome}</td>
</tr></table>
</td></tr>
<tr><td style="background:#ffffff;border:1px solid {BORDA};border-radius:16px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%">
{imagem_topo}
<tr><td style="padding:32px 32px 28px;font-family:{FONTE};color:{TEXTO};">
{conteudo_html}
</td></tr>
</table>
</td></tr>
<tr><td style="padding:20px 8px 0;text-align:center;font-family:{FONTE};font-size:12px;line-height:1.6;color:{TEXTO_FRACO};">
{rodape_html}
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""

    texto = texto.rstrip() + "\n\n--\n"
    if motivo:
        texto += f"{motivo}\n"
    if descadastro:
        texto += f"Não quer mais receber avisos? {descadastro}\n"
    texto += "Simu OAB · simulados gratuitos do Exame de Ordem"
    if site:
        texto += f"\n{site}"
    return EmailPronto(assunto=assunto, texto=texto + "\n", html=html, imagens=imagens)


def html_com_imagens_embutidas(email):
    """HTML do email com as imagens em data: URI, para prévias no navegador.

    cid: só funciona dentro do email de verdade.
    """
    html = email.html
    for imagem in email.imagens:
        dados = base64.b64encode(imagem.conteudo()).decode("ascii")
        html = html.replace(f"cid:{imagem.cid}", f"data:image/{imagem.tipo};base64,{dados}")
    return html
