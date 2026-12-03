"""Aba Cargos do painel admin (só owners): criar cargos e ver quem tem cada um.

Dar um cargo a uma conta é feito em PATCH /api/admin/users/<id>/role.
"""
from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Cargo, Estudante
from app.permissoes import AREAS, eh_owner, exigir_owner, normalizar_areas

cargos_bp = Blueprint("cargos", __name__)
NOME_MAX = 60


def _pessoa(estudante):
    return {"id": estudante.id, "name": estudante.nome, "email": estudante.email}


def _serializar(cargo):
    membros = [m for m in cargo.membros if not m.is_deleted]
    return {
        "id": cargo.id,
        "nome": cargo.nome,
        "permissoes": normalizar_areas(cargo.permissoes),
        "membros": [_pessoa(m) for m in sorted(membros, key=lambda m: m.nome.lower())],
    }


def _ler(dados, parcial=False):
    """Devolve (campos, erro)."""
    if not isinstance(dados, dict):
        return None, "Envie os dados em formato JSON."
    campos = {}
    if "nome" in dados or not parcial:
        nome = dados.get("nome")
        if not isinstance(nome, str) or not nome.strip() or len(nome.strip()) > NOME_MAX:
            return None, f"Dê um nome ao cargo (até {NOME_MAX} caracteres)."
        campos["nome"] = " ".join(nome.split())
    if "permissoes" in dados or not parcial:
        permissoes = dados.get("permissoes")
        if not isinstance(permissoes, list) or not all(
            isinstance(item, str) for item in permissoes
        ):
            return None, "Informe permissoes como uma lista de áreas."
        desconhecidas = sorted(set(permissoes) - {a["id"] for a in AREAS})
        if desconhecidas:
            return None, f"Área desconhecida: {', '.join(desconhecidas)}."
        campos["permissoes"] = normalizar_areas(permissoes)
    if not campos:
        return None, "Nada para mudar."
    return campos, None


def _nome_em_uso(nome, ignorar_id=None):
    consulta = Cargo.query.filter(db.func.lower(Cargo.nome) == nome.lower())
    if ignorar_id is not None:
        consulta = consulta.filter(Cargo.id != ignorar_id)
    return consulta.first() is not None


@cargos_bp.route("/api/admin/cargos", methods=["GET"])
@jwt_required()
def listar_cargos():
    _, erro = exigir_owner()
    if erro:
        return erro

    ativos = Estudante.query.filter(Estudante.is_deleted.is_(False))
    administradores = ativos.filter(Estudante.is_admin.is_(True)).order_by(Estudante.nome.asc()).all()
    return jsonify({
        "areas": AREAS,
        "cargos": [_serializar(c) for c in Cargo.query.order_by(Cargo.nome.asc()).all()],
        "owners": [_pessoa(e) for e in administradores if eh_owner(e)],
        "administradores": [_pessoa(e) for e in administradores if not eh_owner(e)],
    }), 200


@cargos_bp.route("/api/admin/cargos", methods=["POST"])
@jwt_required()
def criar_cargo():
    _, erro = exigir_owner()
    if erro:
        return erro

    campos, problema = _ler(request.get_json(silent=True))
    if problema:
        return jsonify({"erro": problema}), 400
    if _nome_em_uso(campos["nome"]):
        return jsonify({"erro": "Já existe um cargo com esse nome."}), 409

    cargo = Cargo(**campos)
    db.session.add(cargo)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Já existe um cargo com esse nome."}), 409
    return jsonify({"mensagem": "Cargo criado.", "cargo": _serializar(cargo)}), 201


@cargos_bp.route("/api/admin/cargos/<int:cargo_id>", methods=["PATCH"])
@jwt_required()
def editar_cargo(cargo_id):
    _, erro = exigir_owner()
    if erro:
        return erro

    cargo = db.session.get(Cargo, cargo_id)
    if cargo is None:
        return jsonify({"erro": "Cargo não encontrado."}), 404
    campos, problema = _ler(request.get_json(silent=True), parcial=True)
    if problema:
        return jsonify({"erro": problema}), 400
    if "nome" in campos and _nome_em_uso(campos["nome"], cargo.id):
        return jsonify({"erro": "Já existe um cargo com esse nome."}), 409

    for campo, valor in campos.items():
        setattr(cargo, campo, valor)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Já existe um cargo com esse nome."}), 409
    return jsonify({"mensagem": "Cargo atualizado.", "cargo": _serializar(cargo)}), 200


@cargos_bp.route("/api/admin/cargos/<int:cargo_id>", methods=["DELETE"])
@jwt_required()
def excluir_cargo(cargo_id):
    """Apaga o cargo; quem tinha volta a ser aluno comum."""
    _, erro = exigir_owner()
    if erro:
        return erro

    cargo = db.session.get(Cargo, cargo_id)
    if cargo is None:
        return jsonify({"erro": "Cargo não encontrado."}), 404
    afetados = Estudante.query.filter_by(cargo_id=cargo.id).update(
        {Estudante.cargo_id: None}, synchronize_session=False
    )
    db.session.delete(cargo)
    db.session.commit()
    return jsonify({"mensagem": "Cargo excluído.", "membros_afetados": afetados}), 200
