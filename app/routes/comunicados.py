"""Painel admin → Emails → Escrever email: o suporte escreve para os alunos.

Fluxo:
1. POST /api/admin/comunicados/previa monta a prévia e conta quem recebe.
2. POST /api/admin/comunicados cria o envio e coloca cada aluno na fila
   (exige o número de destinatários que o admin confirmou na tela).
3. O painel chama POST /api/admin/comunicados/<id>/lote até acabar. Cada
   chamada manda poucos emails por uma conexão só e devolve o progresso.
   Não dá para usar um processo em segundo plano no PythonAnywhere
   gratuito, e assim o envio também para sozinho se o admin fechar a aba
   (é só abrir de novo e continuar).

Cada aluno recebe o seu email (ninguém vê o endereço de outro). Os avisos
para todos os alunos pulam quem desligou "Receber avisos por email" e
trazem no rodapé o link para parar de receber. Também há um limite de
envios em 24 horas (AVISOS_LIMITE_24H, padrão 400) para não estourar o
limite diário do Gmail (cerca de 500) e sobrar folga para os emails da
conta (código de cadastro, senha).

Também ficam aqui as rotas públicas do link "Parar de receber avisos".
"""
import logging
import os
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import jwt_required
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import func

from app import emails
from app.date_utils import isoformat_utc
from app.email import FalhaDeConexao, email_configurado, enviar, enviar_varios
from app.email_layout import html_com_imagens_embutidas, url_do_site
from app.extensions import db, limiter
from app.models import Comunicado, ComunicadoEnvio, Estudante
from app.routes.admin import exigir_admin
from app.validators import email_valido

comunicados_bp = Blueprint("comunicados", __name__)
logger = logging.getLogger(__name__)

BRASILIA = timezone(timedelta(hours=-3))
LIMITES = {"assunto": 150, "titulo": 120, "corpo": 10000, "botao_texto": 40, "botao_url": 500}
TAMANHO_DO_LOTE = 10
# Um lote que ficou "enviando" por mais que isso foi interrompido (Reload no
# meio). Não reenviamos sozinhos para não correr o risco de mandar duas vezes.
ENVIO_TRAVADO = timedelta(minutes=10)
MAX_SELECIONADOS = 1000


def limite_24h():
    try:
        return max(0, int(os.getenv("AVISOS_LIMITE_24H", "400")))
    except ValueError:
        return 400


# ---------- link "Parar de receber avisos" ----------

def _serializador():
    return URLSafeSerializer(current_app.config["JWT_SECRET_KEY"], salt="avisos-email")


def token_de_avisos(estudante_id):
    return _serializador().dumps(estudante_id)


def _estudante_do_token(token):
    if not isinstance(token, str) or not token or len(token) > 200:
        return None
    try:
        estudante_id = _serializador().loads(token)
    except BadSignature:
        return None
    if not isinstance(estudante_id, int):
        return None
    estudante = db.session.get(Estudante, estudante_id)
    if not estudante or estudante.is_deleted:
        return None
    return estudante


def link_de_descadastro(estudante_id):
    site = url_do_site()
    if not site:
        return None
    return f"{site}/avisos?t={token_de_avisos(estudante_id)}"


@comunicados_bp.route("/api/avisos", methods=["GET"])
@limiter.limit("30 per minute")
def ver_preferencia_de_avisos():
    estudante = _estudante_do_token(request.args.get("t"))
    if not estudante:
        return jsonify({"erro": "Link inválido ou expirado."}), 404
    return jsonify({"aceita_avisos": estudante.aceita_avisos})


@comunicados_bp.route("/api/avisos", methods=["POST"])
@limiter.limit("20 per minute")
def mudar_preferencia_de_avisos():
    """Usado pela página /avisos do site e pelo botão "Cancelar inscrição"
    do Gmail (List-Unsubscribe-Post, que manda o token na URL)."""
    dados = request.get_json(silent=True)
    dados = dados if isinstance(dados, dict) else {}
    estudante = _estudante_do_token(dados.get("t") or request.args.get("t"))
    if not estudante:
        return jsonify({"erro": "Link inválido ou expirado."}), 404
    aceita = dados.get("aceita_avisos", False)
    if not isinstance(aceita, bool):
        return jsonify({"erro": "Preferência inválida."}), 400
    estudante.aceita_avisos = aceita
    db.session.commit()
    return jsonify({"aceita_avisos": estudante.aceita_avisos})


# ---------- conteúdo ----------

def _texto(dados, campo):
    valor = dados.get(campo)
    if valor is None:
        return ""
    if not isinstance(valor, str):
        raise ValueError(f"O campo {campo} é inválido.")
    return valor.strip()


def _ler_conteudo(dados):
    """Valida assunto, título, corpo e botão. Devolve (conteudo, erro)."""
    if not isinstance(dados, dict):
        return None, "Envie os dados em formato JSON."
    try:
        conteudo = {campo: _texto(dados, campo) for campo in LIMITES}
    except ValueError as erro:
        return None, str(erro)
    if not conteudo["assunto"]:
        return None, "Escreva o assunto do email."
    if not conteudo["corpo"]:
        return None, "Escreva o texto do email."
    if "\n" in conteudo["assunto"] or "\r" in conteudo["assunto"]:
        return None, "O assunto precisa ficar numa linha só."
    for campo, limite in LIMITES.items():
        if len(conteudo[campo]) > limite:
            return None, f"O campo {campo.replace('_', ' ')} passou de {limite} caracteres."
    if bool(conteudo["botao_texto"]) != bool(conteudo["botao_url"]):
        return None, "Para o botão, preencha o texto e o link (ou deixe os dois vazios)."
    if conteudo["botao_url"] and not conteudo["botao_url"].startswith("https://"):
        return None, "O link do botão precisa começar com https://."
    if any(c in conteudo["botao_url"] for c in ' "<>\n\r'):
        return None, "O link do botão é inválido."
    return conteudo, None


def _montar(conteudo, estudante, geral, descadastro):
    return emails.aviso_do_suporte(
        estudante.nome, conteudo["assunto"], conteudo["corpo"],
        titulo=conteudo["titulo"], botao_texto=conteudo["botao_texto"],
        botao_url=conteudo["botao_url"], geral=geral, descadastro=descadastro,
    )


def _ler_publico(dados):
    """Devolve (publico, ids, incluir_sem_avisos, erro)."""
    publico = dados.get("publico")
    if publico not in {"todos", "selecionados"}:
        return None, None, False, "Escolha para quem enviar."
    incluir = dados.get("incluir_sem_avisos", False)
    if not isinstance(incluir, bool):
        return None, None, False, "Opção inválida."
    if publico == "todos":
        return publico, None, False, None
    ids = dados.get("estudante_ids")
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > MAX_SELECIONADOS
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        return None, None, False, "Escolha pelo menos um aluno."
    return publico, sorted(set(ids)), incluir, None


def _destinatarios(publico, ids, incluir_sem_avisos):
    """(quem recebe, quantos ficaram de fora por não querer avisos)."""
    consulta = Estudante.query.filter(Estudante.is_deleted.is_(False))
    if publico == "selecionados":
        consulta = consulta.filter(Estudante.id.in_(ids))
    todos = consulta.order_by(Estudante.id.asc()).all()
    if incluir_sem_avisos:
        return todos, 0
    recebem = [estudante for estudante in todos if estudante.aceita_avisos]
    return recebem, len(todos) - len(recebem)


def _cota():
    """Quantos emails ainda cabem nas últimas 24 horas e quando abre vaga."""
    desde = datetime.now(timezone.utc) - timedelta(hours=24)
    usados = ComunicadoEnvio.query.filter(
        ComunicadoEnvio.status == "enviado",
        ComunicadoEnvio.enviado_em >= desde,
    ).count()
    livre_em = None
    if usados >= limite_24h():
        mais_antigo = db.session.query(func.min(ComunicadoEnvio.enviado_em)).filter(
            ComunicadoEnvio.status == "enviado",
            ComunicadoEnvio.enviado_em >= desde,
        ).scalar()
        if mais_antigo is not None:
            if mais_antigo.tzinfo is None:
                mais_antigo = mais_antigo.replace(tzinfo=timezone.utc)
            livre_em = mais_antigo + timedelta(hours=24)
    return {
        "limite_24h": limite_24h(),
        "usados_24h": usados,
        "disponiveis": max(0, limite_24h() - usados),
        "libera_em": isoformat_utc(livre_em),
    }


def _resumo(comunicado):
    pendentes = ComunicadoEnvio.query.filter(
        ComunicadoEnvio.comunicado_id == comunicado.id,
        ComunicadoEnvio.status.in_(("pendente", "enviando")),
    ).count()
    return {
        "id": comunicado.id,
        "assunto": comunicado.assunto,
        "titulo": comunicado.titulo or "",
        "corpo": comunicado.corpo,
        "botao_texto": comunicado.botao_texto or "",
        "botao_url": comunicado.botao_url or "",
        "publico": comunicado.publico,
        "status": comunicado.status,
        "total": comunicado.total,
        "enviados": comunicado.enviados,
        "falhas": comunicado.falhas,
        "ignorados": comunicado.ignorados,
        "pendentes": pendentes,
        "criado_em": isoformat_utc(comunicado.criado_em),
        "concluido_em": isoformat_utc(comunicado.concluido_em),
    }


# ---------- rotas do admin ----------

@comunicados_bp.route("/api/admin/comunicados/previa", methods=["POST"])
@limiter.limit("60 per minute")
@jwt_required()
def previa():
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    dados = request.get_json(silent=True)
    conteudo, erro_conteudo = _ler_conteudo(dados)
    if erro_conteudo:
        return jsonify({"erro": erro_conteudo}), 400
    publico, ids, incluir, erro_publico = _ler_publico(dados)
    resposta = {}
    if not erro_publico:
        recebem, ignorados = _destinatarios(publico, ids, incluir)
        resposta.update({"destinatarios": len(recebem), "ignorados": ignorados})
    geral = publico != "selecionados"
    email = _montar(conteudo, admin, geral, link_de_descadastro(admin.id) if geral else None)
    resposta.update({
        "assunto": email.assunto,
        "html": html_com_imagens_embutidas(email),
        "cota": _cota(),
    })
    saida = jsonify(resposta)
    saida.headers["Cache-Control"] = "no-store"
    return saida


@comunicados_bp.route("/api/admin/comunicados/teste", methods=["POST"])
@limiter.limit("10 per minute")
@limiter.limit("50 per day")
@jwt_required()
def enviar_teste():
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    dados = request.get_json(silent=True)
    conteudo, erro_conteudo = _ler_conteudo(dados)
    if erro_conteudo:
        return jsonify({"erro": erro_conteudo}), 400
    para = dados.get("para")
    if para is None or (isinstance(para, str) and not para.strip()):
        para = admin.email
    elif not email_valido(para):
        return jsonify({"erro": "Informe um email válido para receber o teste."}), 400
    para = para.strip()
    if not email_configurado():
        return jsonify({"erro": "O envio de emails não está configurado no servidor."}), 503
    geral = dados.get("publico") != "selecionados"
    email = _montar(conteudo, admin, geral, link_de_descadastro(admin.id) if geral else None)
    hora = datetime.now(timezone.utc).astimezone(BRASILIA).strftime("%H:%M:%S")
    email.assunto = f"[Teste] {email.assunto} · {hora}"
    try:
        enviar(para, email)
    except (OSError, RuntimeError):
        logger.exception("Falha ao enviar o teste do email do suporte.")
        return jsonify({"erro": "Não foi possível enviar o email agora. Tente de novo."}), 503
    return jsonify({"mensagem": f"Email de teste enviado para {para}."})


@comunicados_bp.route("/api/admin/comunicados", methods=["GET"])
@jwt_required()
def listar():
    _, erro = exigir_admin("emails")
    if erro:
        return erro
    comunicados = Comunicado.query.order_by(Comunicado.id.desc()).limit(30).all()
    return jsonify({
        "comunicados": [_resumo(c) for c in comunicados],
        "cota": _cota(),
        "email_configurado": email_configurado(),
    })


@comunicados_bp.route("/api/admin/comunicados", methods=["POST"])
@limiter.limit("20 per day")
@jwt_required()
def criar():
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    dados = request.get_json(silent=True)
    conteudo, erro_conteudo = _ler_conteudo(dados)
    if erro_conteudo:
        return jsonify({"erro": erro_conteudo}), 400
    publico, ids, incluir, erro_publico = _ler_publico(dados)
    if erro_publico:
        return jsonify({"erro": erro_publico}), 400
    if not email_configurado():
        return jsonify({"erro": "O envio de emails não está configurado no servidor."}), 503
    recebem, ignorados = _destinatarios(publico, ids, incluir)
    if not recebem:
        return jsonify({"erro": "Nenhum aluno vai receber este email."}), 400
    confirmados = dados.get("confirmar_total")
    if confirmados != len(recebem):
        return jsonify({
            "erro": "A lista de destinatários mudou. Confira a prévia de novo.",
            "destinatarios": len(recebem),
        }), 409

    comunicado = Comunicado(
        assunto=conteudo["assunto"],
        titulo=conteudo["titulo"] or None,
        corpo=conteudo["corpo"],
        botao_texto=conteudo["botao_texto"] or None,
        botao_url=conteudo["botao_url"] or None,
        publico=publico,
        total=len(recebem),
        ignorados=ignorados,
        criado_por=admin.id,
    )
    db.session.add(comunicado)
    db.session.flush()
    db.session.add_all(
        ComunicadoEnvio(comunicado_id=comunicado.id, estudante_id=estudante.id)
        for estudante in recebem
    )
    db.session.commit()
    logger.info(
        "Admin %s criou o email %s para %s alunos (%s).",
        admin.id, comunicado.id, len(recebem), publico,
    )
    return jsonify({"comunicado": _resumo(comunicado), "cota": _cota()}), 201


def _cabecalhos(estudante_id):
    """List-Unsubscribe: o Gmail mostra "Cancelar inscrição" ao lado do remetente."""
    token = token_de_avisos(estudante_id)
    api = request.host_url.rstrip("/")
    cabecalhos = {
        "List-Unsubscribe": f"<{api}/api/avisos?t={token}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return cabecalhos


def _finalizar_se_acabou(comunicado):
    restantes = ComunicadoEnvio.query.filter(
        ComunicadoEnvio.comunicado_id == comunicado.id,
        ComunicadoEnvio.status.in_(("pendente", "enviando")),
    ).count()
    if restantes == 0 and comunicado.status == "pendente":
        comunicado.status = "concluido"
        comunicado.concluido_em = datetime.now(timezone.utc)


@comunicados_bp.route("/api/admin/comunicados/<int:comunicado_id>/lote", methods=["POST"])
@limiter.limit("60 per minute")
@jwt_required()
def enviar_lote(comunicado_id):
    _, erro = exigir_admin("emails")
    if erro:
        return erro
    comunicado = db.session.get(Comunicado, comunicado_id)
    if comunicado is None:
        return jsonify({"erro": "Email não encontrado."}), 404
    if comunicado.status != "pendente":
        return jsonify({"comunicado": _resumo(comunicado), "cota": _cota(), "situacao": "fim"})

    agora = datetime.now(timezone.utc)
    travados = ComunicadoEnvio.query.filter(
        ComunicadoEnvio.comunicado_id == comunicado.id,
        ComunicadoEnvio.status == "enviando",
        ComunicadoEnvio.tentado_em < agora - ENVIO_TRAVADO,
    ).update(
        {"status": "falhou", "erro": "envio interrompido (servidor reiniciado?)"},
        synchronize_session=False,
    )
    if travados:
        comunicado.falhas += travados
    db.session.commit()

    cota = _cota()
    if cota["disponiveis"] <= 0:
        _finalizar_se_acabou(comunicado)
        db.session.commit()
        return jsonify({"comunicado": _resumo(comunicado), "cota": cota, "situacao": "limite"})

    candidatos = [
        linha.id for linha in ComunicadoEnvio.query.filter_by(
            comunicado_id=comunicado.id, status="pendente",
        ).order_by(ComunicadoEnvio.id.asc()).limit(min(TAMANHO_DO_LOTE, cota["disponiveis"]))
    ]
    # Marca como "enviando" um por um com UPDATE condicional: se o painel
    # estiver aberto em duas abas, cada aluno é pego por uma só.
    pegos = []
    for envio_id in candidatos:
        alterados = ComunicadoEnvio.query.filter_by(id=envio_id, status="pendente").update(
            {"status": "enviando", "tentado_em": agora}, synchronize_session=False,
        )
        if alterados:
            pegos.append(envio_id)
    db.session.commit()

    envios = ComunicadoEnvio.query.filter(ComunicadoEnvio.id.in_(pegos)).all() if pegos else []
    conteudo = {
        "assunto": comunicado.assunto,
        "titulo": comunicado.titulo or "",
        "corpo": comunicado.corpo,
        "botao_texto": comunicado.botao_texto or "",
        "botao_url": comunicado.botao_url or "",
    }
    geral = comunicado.publico == "todos"
    fila = []
    for envio in envios:
        estudante = db.session.get(Estudante, envio.estudante_id)
        if estudante is None or estudante.is_deleted or (geral and not estudante.aceita_avisos):
            # Excluiu a conta ou desligou os avisos depois que o envio começou.
            envio.status = "cancelado"
            envio.erro = "conta excluída" if not estudante or estudante.is_deleted else "não quer avisos"
            comunicado.ignorados += 1
            comunicado.total -= 1
            continue
        email = _montar(conteudo, estudante, geral, link_de_descadastro(estudante.id))
        fila.append((envio, estudante.email, email, _cabecalhos(estudante.id)))

    situacao = "continua"
    if fila:
        try:
            resultados = enviar_varios([(para, email, cab) for _, para, email, cab in fila])
        except (OSError, RuntimeError):
            logger.exception("Falha ao conectar no servidor de email (email %s).", comunicado.id)
            resultados = [FalhaDeConexao("sem conexão")] * len(fila)
        momento = datetime.now(timezone.utc)
        for (envio, _, _, _), resultado in zip(fila, resultados):
            if resultado is None:
                envio.status = "enviado"
                envio.enviado_em = momento
                envio.erro = None
                comunicado.enviados += 1
            elif isinstance(resultado, FalhaDeConexao):
                # Não chegou a ser tentado: volta para a fila.
                envio.status = "pendente"
                situacao = "erro"
            else:
                envio.status = "falhou"
                envio.erro = resultado[:200]
                comunicado.falhas += 1
    _finalizar_se_acabou(comunicado)
    db.session.commit()

    if comunicado.status == "concluido":
        situacao = "fim"
    resposta = {"comunicado": _resumo(comunicado), "cota": _cota(), "situacao": situacao}
    if situacao == "erro":
        resposta["erro"] = "O servidor de email não respondeu. Os que faltam continuam na fila."
        return jsonify(resposta), 503
    return jsonify(resposta)


@comunicados_bp.route("/api/admin/comunicados/<int:comunicado_id>/cancelar", methods=["POST"])
@jwt_required()
def cancelar(comunicado_id):
    _, erro = exigir_admin("emails")
    if erro:
        return erro
    comunicado = db.session.get(Comunicado, comunicado_id)
    if comunicado is None:
        return jsonify({"erro": "Email não encontrado."}), 404
    if comunicado.status == "pendente":
        ComunicadoEnvio.query.filter_by(
            comunicado_id=comunicado.id, status="pendente",
        ).update({"status": "cancelado"}, synchronize_session=False)
        comunicado.status = "cancelado"
        comunicado.concluido_em = datetime.now(timezone.utc)
        db.session.commit()
    return jsonify({"comunicado": _resumo(comunicado), "cota": _cota()})
