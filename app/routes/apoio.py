"""Botão "Apoie o projeto" (Pix): leitura pública e edição pelo admin."""
import logging
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app.date_utils import isoformat_utc
from app import emails
from app.email import email_configurado, enviar
from app.extensions import db, limiter
from app.models import Configuracao
from app.pix import PADRAO, ErroConfig, gerar_payload, validar_config
from app.routes.admin import exigir_admin

apoio_bp = Blueprint("apoio", __name__)
CHAVE_CONFIG = "apoio_pix"
logger = logging.getLogger(__name__)
# Mudar qualquer um destes muda para onde vai o dinheiro (ou liga/desliga).
CAMPOS_SENSIVEIS = ("ativo", "tipo_chave", "chave", "nome_recebedor", "cidade")


def avisar_mudanca_de_chave(antes, depois, admin):
    """Manda um email ao suporte quando a chave Pix muda.

    Se alguém conseguir entrar numa conta de admin e trocar a chave, o
    aviso chega na hora. Falhar no envio não impede o salvamento.
    """
    from app.routes.suporte import _destinatario_suporte

    if all(antes.get(campo) == depois.get(campo) for campo in CAMPOS_SENSIVEIS):
        return
    destinatario = _destinatario_suporte()
    if not destinatario or not email_configurado():
        return
    mudancas = [(campo, antes.get(campo), depois.get(campo)) for campo in CAMPOS_SENSIVEIS]
    linhas = [
        f"A configuração do botão de apoio (Pix) foi alterada por {admin.nome} "
        f"(conta {admin.id}, {admin.email}).",
        "",
    ] + [
        f"{campo}: {valor_antes!r} -> {valor_depois!r}"
        for campo, valor_antes, valor_depois in mudancas
    ] + [
        "",
        "Se não foi você, entre no painel admin, desligue o botão e troque a senha.",
    ]
    try:
        enviar(destinatario, emails.chave_pix_alterada(admin, mudancas, "\n".join(linhas)))
    except (OSError, RuntimeError):
        logger.exception("Falha ao avisar a mudança da chave Pix.")


def carregar_config():
    """Configuração salva, completada com o padrão (desligado)."""
    linha = db.session.get(Configuracao, CHAVE_CONFIG)
    salva = linha.valor if linha and isinstance(linha.valor, dict) else {}
    return {**PADRAO, **salva}, linha


def config_publica(config):
    """O que qualquer visitante vê. Desligado = nada além de ativo: false."""
    if not config.get("ativo") or not config.get("chave"):
        return {"ativo": False}
    return {
        "ativo": True,
        "titulo": config["titulo"],
        "mensagem": config["mensagem"],
        "texto_botao": config["texto_botao"],
        "locais": config["locais"],
        "tipo_chave": config["tipo_chave"],
        "chave": config["chave"],
        "nome_recebedor": config["nome_recebedor"],
        "cidade": config["cidade"],
        "opcoes": [{"valor": None, "payload": gerar_payload(config)}] + [
            {"valor": valor, "payload": gerar_payload(config, valor)}
            for valor in config["valores"]
        ],
    }


@apoio_bp.route("/api/apoio", methods=["GET"])
@limiter.limit("60 per minute")
def ler_apoio():
    config, _ = carregar_config()
    resposta = jsonify(config_publica(config))
    # Mudanças feitas no admin aparecem em no máximo 1 minuto.
    resposta.headers["Cache-Control"] = "public, max-age=60"
    return resposta


def _resposta_admin(config, linha):
    completa = all(config.get(campo) for campo in ("chave", "nome_recebedor", "cidade"))
    return jsonify({
        "config": config,
        "publico": config_publica(config),
        # Como o botão vai ficar, mesmo desligado (para conferir antes de ligar).
        "previa": config_publica({**config, "ativo": True}) if completa else None,
        "atualizado_em": isoformat_utc(linha.atualizado_em) if linha else None,
    })


@apoio_bp.route("/api/admin/apoio", methods=["GET"])
@jwt_required()
def ler_apoio_admin():
    _, erro = exigir_admin("apoio")
    if erro:
        return erro
    config, linha = carregar_config()
    resposta = _resposta_admin(config, linha)
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@apoio_bp.route("/api/admin/apoio", methods=["PUT"])
@limiter.limit("30 per minute")
@jwt_required()
def salvar_apoio_admin():
    admin, erro = exigir_admin("apoio")
    if erro:
        return erro
    try:
        config = validar_config(request.get_json(silent=True))
    except ErroConfig as erro_config:
        return jsonify({"erro": str(erro_config)}), 400

    antes, _ = carregar_config()
    linha = db.session.get(Configuracao, CHAVE_CONFIG)
    if linha is None:
        linha = Configuracao(chave=CHAVE_CONFIG, valor=config)
        db.session.add(linha)
    linha.valor = config
    linha.atualizado_em = datetime.now(timezone.utc)
    linha.atualizado_por = admin.id
    db.session.commit()
    avisar_mudanca_de_chave(antes, config, admin)
    return _resposta_admin(config, linha)
