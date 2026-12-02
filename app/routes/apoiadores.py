"""Apoiadores: o "Já fiz meu Pix" do site e o agradecimento pelo painel admin.

O Pix com chave fixa não avisa o site quando alguém paga. Então:
1. Quem apoiou informa nome e email (POST /api/apoio/confirmacao).
2. O suporte recebe um aviso por email e o pedido aparece no painel admin.
3. O admin confere no extrato do banco e clica em "Enviar agradecimento"
   (POST /api/admin/apoiadores/<id>/agradecer), que manda o email.
"""
import base64
import logging
import math
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app import emails
from app.date_utils import isoformat_utc
from app.email import email_configurado, enviar
from app.email_layout import url_do_site
from app.extensions import db, limiter
from app.models import Apoiador
from app.routes.admin import exigir_admin
from app.routes.apoio import carregar_config
from app.routes.suporte import _destinatario_suporte, _estudante_logado, _texto
from app.validators import email_valido

apoiadores_bp = Blueprint("apoiadores", __name__)
logger = logging.getLogger(__name__)

MIN_NOME = 2
MAX_NOME = 120
MAX_MENSAGEM = 500
MAX_VALOR = 100_000
MAX_LISTA = 500


def _valor(bruto):
    """Valor informado (opcional). Devolve (valor, erro)."""
    if bruto is None or bruto == "":
        return None, None
    if isinstance(bruto, str):
        bruto = bruto.strip().replace("R$", "").strip().replace(".", "").replace(",", ".")
        try:
            bruto = float(bruto)
        except ValueError:
            return None, "Informe o valor em reais, por exemplo 10 ou 5,50."
    if isinstance(bruto, bool) or not isinstance(bruto, (int, float)) or not math.isfinite(bruto):
        return None, "Informe o valor em reais, por exemplo 10 ou 5,50."
    valor = round(float(bruto), 2)
    if not 0 < valor <= MAX_VALOR:
        return None, "Informe um valor entre R$ 0,01 e R$ 100.000."
    return valor, None


def _serializar(apoiador):
    return {
        "id": apoiador.id,
        "nome": apoiador.nome,
        "email": apoiador.email,
        "valor": apoiador.valor,
        "mensagem": apoiador.mensagem,
        "estudante_id": apoiador.estudante_id,
        "criado_em": isoformat_utc(apoiador.criado_em),
        "agradecido_em": isoformat_utc(apoiador.agradecido_em),
        "envios": apoiador.envios or 0,
    }


def _avisar_suporte(apoiador):
    destinatario = _destinatario_suporte()
    if not destinatario or not email_configurado():
        return
    site = url_do_site()
    url_admin = f"{site}/admin?aba=apoio" if site else None
    try:
        enviar(destinatario, emails.apoio_informado(apoiador, url_admin), reply_to=apoiador.email)
    except (OSError, RuntimeError):
        logger.exception("Falha ao avisar o suporte sobre um novo apoio.")


@apoiadores_bp.route("/api/apoio/confirmacao", methods=["POST"])
@limiter.limit("3 per 10 minutes")
@limiter.limit("10 per day")
@limiter.limit("100 per day", key_func=lambda: "apoio-confirmacao-global")
def informar_apoio():
    config, _ = carregar_config()
    if not config.get("ativo") or not config.get("chave"):
        return jsonify({"erro": "O apoio via Pix não está disponível agora."}), 404

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({"erro": "Envie os dados em JSON."}), 400

    nome = _texto(dados.get("nome"), MAX_NOME + 1)
    if not nome or len(nome) < MIN_NOME:
        return jsonify({"erro": "Informe seu nome."}), 400
    if len(nome) > MAX_NOME:
        return jsonify({"erro": f"O nome pode ter no máximo {MAX_NOME} caracteres."}), 400
    email = dados.get("email")
    if not email_valido(email):
        return jsonify({"erro": "Informe um email válido para receber o agradecimento."}), 400
    email = email.strip().lower()
    valor, erro = _valor(dados.get("valor"))
    if erro:
        return jsonify({"erro": erro}), 400
    mensagem = _texto(dados.get("mensagem"), MAX_MENSAGEM + 1)
    if mensagem and len(mensagem) > MAX_MENSAGEM:
        return jsonify({"erro": f"A mensagem pode ter no máximo {MAX_MENSAGEM} caracteres."}), 400

    estudante = _estudante_logado()
    # Um aviso pendente por email: avisar de novo só atualiza o mesmo pedido.
    apoiador = Apoiador.query.filter_by(email=email, agradecido_em=None).first()
    if apoiador is None:
        apoiador = Apoiador(email=email)
        db.session.add(apoiador)
    apoiador.nome = nome
    apoiador.valor = valor
    apoiador.mensagem = mensagem
    apoiador.estudante_id = estudante.id if estudante else None
    apoiador.criado_em = datetime.now(timezone.utc)
    db.session.commit()

    _avisar_suporte(apoiador)
    return jsonify({
        "mensagem": "Obrigado! Assim que o Pix for conferido, você recebe um email de agradecimento."
    }), 201


@apoiadores_bp.route("/api/admin/apoiadores", methods=["GET"])
@jwt_required()
def listar_apoiadores():
    _, erro = exigir_admin()
    if erro:
        return erro
    apoiadores = (
        Apoiador.query
        .order_by(Apoiador.agradecido_em.isnot(None), Apoiador.criado_em.desc())
        .limit(MAX_LISTA)
        .all()
    )
    resposta = jsonify({
        "apoiadores": [_serializar(apoiador) for apoiador in apoiadores],
        "pendentes": Apoiador.query.filter_by(agradecido_em=None).count(),
        "email_configurado": email_configurado(),
    })
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@apoiadores_bp.route("/api/admin/apoiadores/<int:apoiador_id>/agradecer", methods=["POST"])
@limiter.limit("30 per minute")
@jwt_required()
def agradecer_apoiador(apoiador_id):
    admin, erro = exigir_admin()
    if erro:
        return erro
    apoiador = db.session.get(Apoiador, apoiador_id)
    if apoiador is None:
        return jsonify({"erro": "Apoiador não encontrado."}), 404
    dados = request.get_json(silent=True) or {}
    if apoiador.agradecido_em and not (isinstance(dados, dict) and dados.get("reenviar") is True):
        return jsonify({"erro": "O agradecimento já foi enviado para esta pessoa."}), 409
    if not email_configurado():
        return jsonify({"erro": "O envio de emails não está configurado no servidor."}), 503

    try:
        enviar(apoiador.email, emails.agradecimento(apoiador.nome))
    except (OSError, RuntimeError):
        logger.exception("Falha ao enviar o agradecimento ao apoiador %s.", apoiador.id)
        return jsonify({"erro": "Não foi possível enviar o email agora. Tente de novo."}), 503

    apoiador.agradecido_em = datetime.now(timezone.utc)
    apoiador.agradecido_por = admin.id
    apoiador.envios = (apoiador.envios or 0) + 1
    db.session.commit()
    return jsonify({"apoiador": _serializar(apoiador)}), 200


@apoiadores_bp.route("/api/admin/apoiadores/<int:apoiador_id>", methods=["DELETE"])
@jwt_required()
def remover_apoiador(apoiador_id):
    _, erro = exigir_admin()
    if erro:
        return erro
    apoiador = db.session.get(Apoiador, apoiador_id)
    if apoiador is None:
        return jsonify({"erro": "Apoiador não encontrado."}), 404
    db.session.delete(apoiador)
    db.session.commit()
    return jsonify({"mensagem": "Aviso removido."}), 200


@apoiadores_bp.route("/api/admin/apoiadores/previa-email", methods=["GET"])
@jwt_required()
def previa_do_agradecimento():
    """O email de agradecimento como o apoiador vai ver (para o painel admin).

    As imagens vão como data: URI, porque cid: só funciona dentro do email.
    """
    _, erro = exigir_admin()
    if erro:
        return erro
    nome = _texto(request.args.get("nome"), MAX_NOME) or "Maria Silva"
    email = emails.agradecimento(nome)
    html = email.html
    for imagem in email.imagens:
        dados = base64.b64encode(imagem.conteudo()).decode("ascii")
        html = html.replace(f"cid:{imagem.cid}", f"data:image/{imagem.tipo};base64,{dados}")
    resposta = jsonify({"assunto": email.assunto, "html": html, "texto": email.texto})
    resposta.headers["Cache-Control"] = "no-store"
    return resposta
