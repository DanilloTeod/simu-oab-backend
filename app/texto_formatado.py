"""Formatação simples para os emails escritos pelo suporte.

O admin escreve em texto puro, com poucas marcações no estilo Markdown:

- linha em branco separa parágrafos; Enter dentro do parágrafo quebra a linha;
- linhas começando com "- " ou "* " viram lista;
- **negrito**;
- [texto do link](https://...) e endereços https:// soltos viram links.

Nada de HTML livre: todo o texto é escapado antes, e só links http(s)
são aceitos. Assim um email nunca carrega script, imagem de rastreio ou
estilo quebrado.
"""
import re
from html import escape

from app import email_layout as ui

_INLINE = re.compile(
    r"\[(?P<rotulo>[^\]\n]{1,200})\]\((?P<url>https?://[^\s()<>]{1,500})\)"
    r"|(?P<solta>https?://[^\s<>()\[\]]{1,500})"
    r"|\*\*(?P<negrito>[^*\n]{1,500})\*\*"
)
_ITEM = re.compile(r"^\s*[-*]\s+(.*)$")
_PONTUACAO_FINAL = ".,;:!?"


def _link(url, rotulo):
    return (
        f'<a href="{escape(url, quote=True)}" target="_blank" '
        f'style="color:{ui.AZUL_ESCURO};">{escape(rotulo)}</a>'
    )


def _linha_html(linha):
    partes = []
    pos = 0
    for achado in _INLINE.finditer(linha):
        partes.append(escape(linha[pos:achado.start()]))
        if achado.group("url"):
            partes.append(_link(achado.group("url"), achado.group("rotulo")))
        elif achado.group("solta"):
            url = achado.group("solta")
            sobra = ""
            while url and url[-1] in _PONTUACAO_FINAL:
                sobra = url[-1] + sobra
                url = url[:-1]
            partes.append(_link(url, url) + escape(sobra))
        else:
            partes.append(f"<strong>{escape(achado.group('negrito'))}</strong>")
        pos = achado.end()
    partes.append(escape(linha[pos:]))
    return "".join(partes)


def _linha_texto(linha):
    def trocar(achado):
        if achado.group("url"):
            return f"{achado.group('rotulo')} ({achado.group('url')})"
        if achado.group("solta"):
            return achado.group("solta")
        return achado.group("negrito")
    return _INLINE.sub(trocar, linha)


def _blocos(texto):
    texto = texto.replace("\r\n", "\n").replace("\r", "\n").strip()
    return [bloco for bloco in re.split(r"\n\s*\n", texto) if bloco.strip()]


def para_html(texto):
    """HTML do corpo (parágrafos e listas), pronto para ir no cartão."""
    html = []
    for bloco in _blocos(texto):
        linhas = [linha.rstrip() for linha in bloco.split("\n")]
        itens = [_ITEM.match(linha) for linha in linhas]
        if all(itens):
            lis = "".join(
                f'<li style="margin:0 0 6px;">{_linha_html(item.group(1))}</li>'
                for item in itens
            )
            html.append(
                f'<ul style="margin:0 0 16px;padding-left:22px;font-size:16px;'
                f'line-height:1.6;color:{ui.TEXTO};">{lis}</ul>'
            )
        else:
            conteudo = "<br>".join(_linha_html(linha) for linha in linhas)
            html.append(
                f'<p style="margin:0 0 16px;font-size:16px;line-height:1.6;'
                f'color:{ui.TEXTO};">{conteudo}</p>'
            )
    return "".join(html)


def para_texto(texto):
    """Versão em texto puro (links viram "rótulo (url)")."""
    return "\n\n".join(
        "\n".join(_linha_texto(linha.rstrip()) for linha in bloco.split("\n"))
        for bloco in _blocos(texto)
    )
