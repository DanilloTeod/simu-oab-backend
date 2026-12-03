"""Novidades do site: leitura pública e edição à mão pelo admin."""
from datetime import date, datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import IntegrityError

from app.date_utils import isoformat_utc
from app.extensions import db, limiter
from app.models import Configuracao, Novidade
from app.novidades_iniciais import NOVIDADES_INICIAIS
from app.routes.admin import exigir_admin

novidades_bp = Blueprint("novidades", __name__)

TIPOS = ("novo", "melhoria", "correcao")
MAX_ITENS = 10
CHAVE_SEMEADA = "novidades_iniciais"


class ErroNovidade(ValueError):
    pass


def semear_novidades_iniciais():
    """Grava as primeiras novidades uma única vez (apagar todas não as traz de volta)."""
    if db.session.get(Configuracao, CHAVE_SEMEADA):
        return
    if not Novidade.query.first():
        for dados in reversed(NOVIDADES_INICIAIS):
            db.session.add(Novidade(**validar(dados)))
    db.session.add(Configuracao(chave=CHAVE_SEMEADA, valor={"feito": True}))
    try:
        db.session.commit()
    except IntegrityError:
        # Duas requisições ao mesmo tempo na primeira vez: a outra já semeou.
        db.session.rollback()


def _texto(dados, campo, maximo, obrigatorio=True, minimo=1):
    valor = dados.get(campo)
    if valor is None and not obrigatorio:
        return None
    if not isinstance(valor, str):
        raise ErroNovidade(f"Informe o campo {campo}.")
    valor = valor.strip()
    if not valor and not obrigatorio:
        return None
    if len(valor) < minimo or len(valor) > maximo:
        raise ErroNovidade(f"O campo {campo} deve ter entre {minimo} e {maximo} caracteres.")
    return valor


def validar(dados):
    """Confere e normaliza o que veio do formulário do admin."""
    if not isinstance(dados, dict):
        raise ErroNovidade("Envie os dados da novidade.")

    data_texto = dados.get("data")
    if data_texto in (None, ""):
        data = datetime.now(timezone.utc).date()
    else:
        try:
            data = date.fromisoformat(str(data_texto))
        except ValueError as erro:
            raise ErroNovidade("Data inválida. Use o formato AAAA-MM-DD.") from erro

    tipo = dados.get("tipo", "novo")
    if tipo not in TIPOS:
        raise ErroNovidade("Tipo inválido. Use novo, melhoria ou correcao.")

    itens_brutos = dados.get("itens") or []
    if not isinstance(itens_brutos, list):
        raise ErroNovidade("Os itens devem ser uma lista.")
    itens = [item.strip() for item in itens_brutos if isinstance(item, str) and item.strip()]
    if len(itens) > MAX_ITENS:
        raise ErroNovidade(f"Use no máximo {MAX_ITENS} itens.")
    if any(len(item) > 300 for item in itens):
        raise ErroNovidade("Cada item pode ter até 300 caracteres.")

    link_to = _texto(dados, "link_to", 200, obrigatorio=False)
    link_label = _texto(dados, "link_label", 60, obrigatorio=False)
    if link_to and (not link_to.startswith("/") or link_to.startswith("//")):
        raise ErroNovidade("O link deve ser uma página do site, começando com /. Ex.: /conta/historico")
    if bool(link_to) != bool(link_label):
        raise ErroNovidade("Para mostrar um link, preencha o endereço e o texto do botão.")

    publicada = dados.get("publicada", True)
    if not isinstance(publicada, bool):
        raise ErroNovidade("O campo publicada deve ser verdadeiro ou falso.")

    return {
        "data": data,
        "tipo": tipo,
        "titulo": _texto(dados, "titulo", 120, minimo=3),
        "texto": _texto(dados, "texto", 1000),
        "itens": itens,
        "link_to": link_to,
        "link_label": link_label,
        "publicada": publicada,
    }


def _ordenadas(consulta):
    return consulta.order_by(Novidade.data.desc(), Novidade.id.desc()).all()


def serializar(novidade, admin=False):
    dados = {
        "id": novidade.id,
        "data": novidade.data.isoformat(),
        "tipo": novidade.tipo,
        "titulo": novidade.titulo,
        "texto": novidade.texto,
        "itens": novidade.itens or [],
        "link": (
            {"to": novidade.link_to, "label": novidade.link_label}
            if novidade.link_to else None
        ),
    }
    if admin:
        dados["publicada"] = novidade.publicada
        dados["atualizado_em"] = isoformat_utc(novidade.atualizado_em)
    return dados


@novidades_bp.route("/api/novidades", methods=["GET"])
@limiter.limit("60 per minute")
def listar_novidades():
    """Novidades publicadas. Com ?resumo=1 devolve só a data da mais recente (aviso de "novo")."""
    semear_novidades_iniciais()
    publicadas = Novidade.query.filter_by(publicada=True)
    mais_recente = publicadas.order_by(Novidade.data.desc()).first()
    corpo = {"ultima": mais_recente.data.isoformat() if mais_recente else None}
    if request.args.get("resumo") != "1":
        corpo["novidades"] = [serializar(item) for item in _ordenadas(publicadas)]
    resposta = jsonify(corpo)
    # Uma novidade publicada no admin aparece para os alunos em até 5 minutos.
    resposta.headers["Cache-Control"] = "public, max-age=300"
    return resposta


@novidades_bp.route("/api/admin/novidades", methods=["GET"])
@jwt_required()
def listar_novidades_admin():
    _, erro = exigir_admin("novidades")
    if erro:
        return erro
    semear_novidades_iniciais()
    resposta = jsonify({"novidades": [serializar(item, admin=True) for item in _ordenadas(Novidade.query)]})
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@novidades_bp.route("/api/admin/novidades", methods=["POST"])
@limiter.limit("30 per minute")
@jwt_required()
def criar_novidade():
    admin, erro = exigir_admin("novidades")
    if erro:
        return erro
    try:
        dados = validar(request.get_json(silent=True))
    except ErroNovidade as erro_validacao:
        return jsonify({"erro": str(erro_validacao)}), 400
    novidade = Novidade(**dados, atualizado_por=admin.id)
    db.session.add(novidade)
    db.session.commit()
    return jsonify(serializar(novidade, admin=True)), 201


@novidades_bp.route("/api/admin/novidades/<int:novidade_id>", methods=["PUT"])
@limiter.limit("30 per minute")
@jwt_required()
def editar_novidade(novidade_id):
    admin, erro = exigir_admin("novidades")
    if erro:
        return erro
    novidade = db.session.get(Novidade, novidade_id)
    if not novidade:
        return jsonify({"erro": "Novidade não encontrada."}), 404
    try:
        dados = validar(request.get_json(silent=True))
    except ErroNovidade as erro_validacao:
        return jsonify({"erro": str(erro_validacao)}), 400
    for campo, valor in dados.items():
        setattr(novidade, campo, valor)
    novidade.atualizado_em = datetime.now(timezone.utc)
    novidade.atualizado_por = admin.id
    db.session.commit()
    return jsonify(serializar(novidade, admin=True))


@novidades_bp.route("/api/admin/novidades/<int:novidade_id>", methods=["DELETE"])
@limiter.limit("30 per minute")
@jwt_required()
def apagar_novidade(novidade_id):
    _, erro = exigir_admin("novidades")
    if erro:
        return erro
    novidade = db.session.get(Novidade, novidade_id)
    if not novidade:
        return jsonify({"erro": "Novidade não encontrada."}), 404
    db.session.delete(novidade)
    db.session.commit()
    return jsonify({"ok": True})
