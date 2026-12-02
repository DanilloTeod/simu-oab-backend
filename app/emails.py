"""Textos de cada email que o site envia, já na moldura de app/email_layout.py.

Cada função devolve um EmailPronto (assunto, texto puro, HTML e imagens);
quem envia é app.email.enviar().
"""
from urllib.parse import urlencode

from app import email_layout as ui

# Quem assina os emails enviados aos alunos.
ASSINATURA = "Danillo Teodoro"


def _primeiro_nome(nome):
    partes = (nome or "").split()
    return partes[0] if partes else "tudo bem"


def redefinicao_de_senha(reset_url):
    texto = (
        "Recebemos uma solicitação para redefinir sua senha. "
        f"Use este link em até uma hora: {reset_url}\n\n"
        "Se você não solicitou a redefinição, ignore este email."
    )
    conteudo = (
        ui.titulo("Redefinir sua senha")
        + ui.paragrafo(
            "Recebemos um pedido para criar uma nova senha para a sua conta. "
            "Clique no botão abaixo. O link vale por uma hora."
        )
        + ui.botao(reset_url, "Criar nova senha")
        + ui.link_extenso(reset_url)
        + ui.paragrafo(
            "Se não foi você que pediu, pode ignorar este email: sua senha "
            "continua a mesma.",
            cor=ui.TEXTO_SUAVE, tamanho=14, margem="0",
        )
    )
    return ui.montar(
        "Redefinição de senha", conteudo, texto,
        resumo="Use o link em até uma hora para criar uma nova senha.",
        motivo="Você recebeu este email porque alguém pediu para redefinir a senha desta conta.",
    )


def link_de_confirmacao(email, codigo):
    """Abre a tela de confirmação com o código já preenchido.

    Os dados vão depois do # (fragmento): o navegador não manda essa parte
    para nenhum servidor, então não aparecem em logs nem em estatísticas.
    O site só preenche o campo; a pessoa ainda toca em "Confirmar".
    """
    site = ui.url_do_site()
    if not site:
        return None
    return f"{site}/cadastro#{urlencode({'email': email, 'codigo': codigo})}"


def codigo_de_cadastro(nome, codigo, minutos, email=None):
    primeiro = _primeiro_nome(nome)
    link = link_de_confirmacao(email, codigo) if email else None
    texto = (
        f"Olá, {primeiro}!\n\n"
        f"Seu código para confirmar a conta no Simulado OAB é: {codigo}\n\n"
        + (f"Ou abra este link para preencher o código: {link}\n\n" if link else "")
        + f"Ele vale por {minutos} minutos. "
        "Se você não pediu este cadastro, ignore este email."
    )
    conteudo = ui.titulo(f"Olá, {primeiro}!")
    if link:
        conteudo += (
            ui.paragrafo("Falta só um passo para criar sua conta. Toque no botão para confirmar:")
            + ui.botao(link, "Confirmar minha conta")
            + ui.paragrafo(
                "Ou copie o código e cole no site (toque e segure para copiar):",
                cor=ui.TEXTO_SUAVE, tamanho=14, margem="0 0 8px",
            )
        )
    else:
        conteudo += ui.paragrafo("Falta só um passo para criar sua conta. Digite este código no site:")
    conteudo += ui.codigo_destaque(codigo) + ui.paragrafo(
        f"Ele vale por {minutos} minutos. Se você não pediu este cadastro, "
        "ignore este email.",
        cor=ui.TEXTO_SUAVE, tamanho=14, margem="0",
    )
    return ui.montar(
        f"Seu código de confirmação: {codigo}", conteudo, texto,
        resumo=f"Seu código é {codigo}. Ele vale por {minutos} minutos.",
        motivo="Você recebeu este email porque este endereço foi usado num cadastro no Simu OAB.",
    )


def mensagem_ao_suporte(assunto, texto, mensagem, remetente, envio, questao=None):
    """Email interno: o que um aluno escreveu no "Falar com o suporte".

    remetente, envio e questao são listas de pares (campo, valor).
    questao pode trazer "enunciado" e "alternativas" à parte.
    """
    conteudo = (
        ui.titulo("Erro reportado numa questão" if questao else "Nova mensagem de suporte")
        + ui.caixa(mensagem, rotulo="Mensagem")
        + ui.tabela(remetente, rotulo="Enviado por")
    )
    if questao:
        conteudo += ui.tabela(questao["campos"], rotulo="Questão")
        if questao.get("enunciado"):
            conteudo += ui.caixa(questao["enunciado"], rotulo="Enunciado")
        if questao.get("alternativas"):
            conteudo += ui.tabela(
                [(f"{opcao.upper()})", texto_alt) for opcao, texto_alt in questao["alternativas"]],
                rotulo="Alternativas",
            )
    conteudo += ui.tabela(envio, rotulo="Detalhes do envio")
    conteudo += ui.paragrafo(
        "Responda este email para falar direto com o aluno (quando houver email de contato).",
        cor=ui.TEXTO_SUAVE, tamanho=13, margem="0",
    )
    return ui.montar(
        assunto, conteudo, texto,
        resumo=mensagem[:120],
        motivo="Mensagem enviada pelo formulário de suporte do site.",
    )


def chave_pix_alterada(admin, mudancas, texto):
    """Email interno: a configuração do Pix mudou. mudancas = [(campo, antes, depois)]."""
    conteudo = (
        ui.titulo("A chave Pix do site foi alterada")
        + ui.paragrafo(
            f"A configuração do botão de apoio foi alterada por {admin.nome} "
            f"(conta {admin.id}, {admin.email})."
        )
        + ui.tabela(
            [(campo, f"{antes!r} → {depois!r}") for campo, antes, depois in mudancas],
            rotulo="Campos",
        )
        + ui.caixa(
            "Se não foi você, entre no painel admin, desligue o botão e troque a senha.",
            rotulo="Atenção",
        )
    )
    return ui.montar(
        "[Simu OAB] Chave Pix alterada", conteudo, texto,
        resumo="A configuração do botão de apoio (Pix) mudou.",
        motivo="Aviso automático de segurança do painel admin.",
    )


def apoio_informado(apoiador, url_admin=None):
    """Email interno: alguém disse que fez um Pix de apoio."""
    campos = [("Nome", apoiador.nome), ("Email", apoiador.email)]
    if apoiador.valor is not None:
        campos.append(("Valor informado", formatar_valor(apoiador.valor)))
    if apoiador.estudante_id:
        campos.append(("Conta", f"{apoiador.estudante_id}"))
    linhas = [f"{campo}: {valor}" for campo, valor in campos]
    if apoiador.mensagem:
        linhas += ["", "Mensagem:", apoiador.mensagem]
    linhas += [
        "",
        "Confira no extrato do banco e envie o agradecimento pelo painel admin"
        + (f": {url_admin}" if url_admin else " (aba Apoio).") ,
    ]
    conteudo = (
        ui.titulo("Alguém disse que apoiou o projeto")
        + ui.tabela(campos)
    )
    if apoiador.mensagem:
        conteudo += ui.caixa(apoiador.mensagem, rotulo="Mensagem")
    conteudo += ui.paragrafo(
        "Confira o Pix no extrato do banco e envie o agradecimento pelo painel admin."
    )
    if url_admin:
        conteudo += ui.botao(url_admin, "Abrir lista de apoiadores")
    return ui.montar(
        f"[Simu OAB] Novo apoio informado: {apoiador.nome}", conteudo, "\n".join(linhas),
        resumo=f"{apoiador.nome} informou um Pix de apoio.",
        motivo="Aviso automático do botão \"Já fiz meu Pix\".",
    )


def agradecimento(nome):
    primeiro = _primeiro_nome(nome)
    paragrafos = [
        "Recebi seu Pix e queria agradecer de verdade. O Simu OAB é feito por "
        "uma pessoa só, e cada apoio ajuda a manter o site no ar, gratuito e "
        "com mais questões a cada edição.",
        "Bons estudos e boa prova! Se tiver qualquer sugestão, é só responder este email.",
    ]
    texto = f"Olá, {primeiro}!\n\n" + "\n\n".join(paragrafos) + f"\n\n{ASSINATURA}\nSimu OAB"
    conteudo = ui.titulo(f"Olá, {primeiro}!") + "".join(ui.paragrafo(p) for p in paragrafos)
    site = ui.url_do_site()
    if site:
        conteudo += ui.botao(site, "Continuar estudando")
    conteudo += ui.assinatura(ASSINATURA)
    return ui.montar(
        "Obrigado por apoiar o Simu OAB 💙", conteudo, texto,
        resumo="Recebi seu Pix e queria agradecer de verdade.",
        motivo="Você recebeu este email porque informou um apoio via Pix no Simu OAB.",
        destaque=ui.AGRADECIMENTO,
    )


def formatar_valor(valor):
    reais = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {reais}"


MOTIVO_AVISO_GERAL = (
    "Você recebeu este aviso porque tem uma conta no Simu OAB."
)
MOTIVO_MENSAGEM_DIRETA = (
    "Você recebeu esta mensagem do suporte do Simu OAB porque tem uma conta no site."
)


def trocar_nome(texto, nome):
    """Troca {nome} pelo primeiro nome do aluno."""
    return (texto or "").replace("{nome}", _primeiro_nome(nome))


def aviso_do_suporte(nome, assunto, corpo, *, titulo="", botao_texto="", botao_url="",
                     geral=True, descadastro=None):
    """Email escrito pelo suporte no painel admin (Admin → Emails → Escrever).

    geral: True para "todos os alunos" (rodapé de aviso); False para alunos
    escolhidos um a um. descadastro: link para parar de receber avisos.
    """
    from app import texto_formatado

    assunto = trocar_nome(assunto, nome)
    titulo = trocar_nome(titulo, nome).strip()
    corpo = trocar_nome(corpo, nome)

    conteudo = ui.titulo(titulo) if titulo else ""
    conteudo += texto_formatado.para_html(corpo)
    texto = (f"{titulo}\n\n" if titulo else "") + texto_formatado.para_texto(corpo)
    if botao_texto and botao_url:
        conteudo += ui.botao(botao_url, botao_texto)
        texto += f"\n\n{botao_texto}: {botao_url}"
    conteudo += ui.assinatura(ASSINATURA, "Suporte Simu OAB")
    texto += f"\n\n{ASSINATURA}\nSuporte Simu OAB"

    resumo = texto_formatado.para_texto(corpo).replace("\n", " ")[:140]
    return ui.montar(
        assunto, conteudo, texto,
        resumo=resumo,
        motivo=MOTIVO_AVISO_GERAL if geral else MOTIVO_MENSAGEM_DIRETA,
        descadastro=descadastro,
    )
