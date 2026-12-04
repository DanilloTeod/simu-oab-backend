
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import get_jwt, get_jwt_identity, jwt_required
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import generate_password_hash

from app import emails
from app.email import enviar, enviar_email
from app.extensions import db
from app.extensions import limiter
from app.models import CadastroPendente, Estudante, TrocaEmailPendente
from app.sessions import encerrar_sessao, iniciar_sessao, token_da_sessao
from app.temas import temas_extras_do_estudante
from app.validators import EMAIL_PATTERN, email_valido, erro_de_senha
from flask_limiter.util import get_remote_address
from app.permissoes import emails_owner, tem_acesso_ao_painel


auth_bp = Blueprint("auth", __name__)
RESET_TOKEN_MAX_AGE = 60 * 60
RESET_REQUEST_RESPONSE = {
    "mensagem": (
        "Se a conta estiver cadastrada, você receberá um email "
        "com instruções para redefinir a senha."
    )
}


def _serializador_redefinicao():
    return URLSafeTimedSerializer(
        os.getenv("RESET_SECRET_KEY") or current_app.config["JWT_SECRET_KEY"],
        salt="password-reset",
    )


def _token_de_redefinicao(estudante):
    return _serializador_redefinicao().dumps({
        "estudante_id": estudante.id,
        "auth_version": estudante.auth_version,
    })


def _enviar_email_redefinicao(email, token):
    frontend_url = os.getenv("FRONTEND_URL")
    if not frontend_url or not frontend_url.strip():
        raise RuntimeError(
            "Configuração de email incompleta; defina: FRONTEND_URL"
        )
    frontend_url = frontend_url.strip().rstrip("/")
    reset_url = f"{frontend_url}/?{urlencode({'reset_token': token})}"
    enviar(email, emails.redefinicao_de_senha(reset_url))


def email_configurado_como_admin(email):
    emails_admin = {
        item.strip().lower()
        for item in os.getenv("ADMIN_EMAILS", "").split(",")
        if item.strip()
    } | emails_owner()
    return email.strip().lower() in emails_admin


def estudante_pode_usar_tema_pessoal(estudante):
    return "personal" in temas_extras_do_estudante(estudante)


# Cadastro público (em duas etapas: dados -> código enviado por email)
CODIGO_CADASTRO_VALIDADE = timedelta(minutes=15)
CODIGO_CADASTRO_MAX_TENTATIVAS = 5
CODIGO_CADASTRO_INTERVALO_REENVIO = timedelta(seconds=60)
CODIGO_INVALIDO = "Código inválido ou expirado. Peça um novo código."
REENVIO_RESPOSTA = {
    "mensagem": "Se houver um cadastro aguardando confirmação, enviamos um novo código."
}


def _agora():
    return datetime.now(timezone.utc)


def _como_utc(momento):
    if momento.tzinfo is None:
        return momento.replace(tzinfo=timezone.utc)
    return momento


def _hash_codigo(email, codigo):
    chave = current_app.config["JWT_SECRET_KEY"].encode("utf-8")
    return hmac.new(
        chave, f"cadastro:{email}:{codigo}".encode("utf-8"), hashlib.sha256,
    ).hexdigest()


def _novo_codigo(pendente):
    """Gera um código novo para o cadastro pendente e devolve o código."""
    codigo = f"{secrets.randbelow(10**6):06d}"
    agora = _agora()
    pendente.codigo_hash = _hash_codigo(pendente.email, codigo)
    pendente.tentativas = 0
    pendente.enviado_em = agora
    pendente.expira_em = agora + CODIGO_CADASTRO_VALIDADE
    return codigo


def _enviar_codigo_cadastro(email, nome, codigo):
    minutos = int(CODIGO_CADASTRO_VALIDADE.total_seconds() // 60)
    enviar(email, emails.codigo_de_cadastro(nome, codigo, minutos, email))


def _registrar_falha_envio_codigo():
    current_app.logger.exception(
        "Falha ao enviar o código de confirmação de cadastro. "
        "Verifique BREVO_API_KEY (ou SMTP_HOST, SMTP_PORT, SMTP_USERNAME, "
        "SMTP_PASSWORD, SMTP_USE_TLS) e MAIL_FROM."
    )


def _falha_envio_codigo():
    return jsonify({
        "erro": (
            "Não foi possível enviar o código para o seu email agora. "
            "Tente novamente em alguns minutos."
        )
    }), 503


@auth_bp.route("/api/cadastro", methods=["POST"])
@limiter.limit("5 per hour")
def cadastrar():
    dados = request.get_json(silent=True)

    if not isinstance(dados, dict):
        return jsonify({"erro": "Envie os dados em formato JSON."}), 400

    nome = dados.get("nome")
    email = dados.get("email")
    senha = dados.get("senha")

    if not all(
        isinstance(campo, str) and campo.strip()
        for campo in (nome, email, senha)
    ):
        return jsonify({"erro": "Preencha todos os campos!"}), 400

    nome = nome.strip()
    email = email.strip().lower()

    if len(nome) > 120 or len(email) > 150:
        return jsonify({"erro": "Nome ou email excede o tamanho permitido."}), 400

    if not email_valido(email):
        return jsonify({"erro": "Informe um email válido."}), 400

    erro_senha = erro_de_senha(senha)
    if erro_senha:
        return jsonify({"erro": erro_senha}), 400

    if Estudante.query.filter_by(email=email).first():
        return jsonify({
            "erro": "Este email já está cadastrado."
        }), 409

    # Refazer o cadastro com o mesmo email substitui o pendente anterior
    # (nome, senha e código novos).
    pendente = CadastroPendente.query.filter_by(email=email).first()
    if pendente is None:
        pendente = CadastroPendente(email=email)
        db.session.add(pendente)
    pendente.nome = nome
    pendente.senha_hash = generate_password_hash(senha)
    codigo = _novo_codigo(pendente)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({
            "erro": "Não foi possível cadastrar. Tente novamente."
        }), 409

    try:
        _enviar_codigo_cadastro(email, nome, codigo)
    except Exception:
        _registrar_falha_envio_codigo()
        return _falha_envio_codigo()

    return jsonify({
        "mensagem": "Enviamos um código de confirmação para o seu email.",
        "verificacao_pendente": True,
        "email": email,
    }), 202


@auth_bp.route("/api/cadastro/confirmar", methods=["POST"])
@limiter.limit("20 per hour")
def confirmar_cadastro():
    dados = request.get_json(silent=True)
    email = dados.get("email") if isinstance(dados, dict) else None
    codigo = dados.get("codigo") if isinstance(dados, dict) else None
    if not isinstance(email, str) or not isinstance(codigo, str):
        return jsonify({"erro": "Informe o email e o código."}), 400

    email = email.strip().lower()
    codigo = "".join(codigo.split())
    pendente = CadastroPendente.query.filter_by(email=email).first()
    if (
        pendente is None
        or _como_utc(pendente.expira_em) <= _agora()
        or pendente.tentativas >= CODIGO_CADASTRO_MAX_TENTATIVAS
    ):
        return jsonify({"erro": CODIGO_INVALIDO}), 400

    if not hmac.compare_digest(
        pendente.codigo_hash, _hash_codigo(email, codigo)
    ):
        pendente.tentativas += 1
        db.session.commit()
        restantes = CODIGO_CADASTRO_MAX_TENTATIVAS - pendente.tentativas
        if restantes <= 0:
            return jsonify({"erro": CODIGO_INVALIDO}), 400
        return jsonify({
            "erro": (
                "Código incorreto. "
                + ("Resta 1 tentativa." if restantes == 1
                   else f"Restam {restantes} tentativas.")
            )
        }), 400

    if Estudante.query.filter_by(email=email).first():
        db.session.delete(pendente)
        db.session.commit()
        return jsonify({"erro": "Este email já está cadastrado."}), 409

    estudante = Estudante(
        nome=pendente.nome,
        email=email,
        senha_hash=pendente.senha_hash,
        is_admin=email_configurado_como_admin(email),
        last_activity_at=_agora(),
    )
    db.session.add(estudante)
    db.session.delete(pendente)
    try:
        db.session.flush()
        resposta = _resposta_de_login(estudante)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Este email já está cadastrado."}), 409

    return jsonify({**resposta, "mensagem": "Conta confirmada!"}), 201


@auth_bp.route("/api/cadastro/reenviar", methods=["POST"])
@limiter.limit("5 per hour")
def reenviar_codigo_cadastro():
    dados = request.get_json(silent=True)
    email = dados.get("email") if isinstance(dados, dict) else None
    if not isinstance(email, str) or not email.strip():
        return jsonify({"erro": "Informe o email."}), 400

    email = email.strip().lower()
    pendente = CadastroPendente.query.filter_by(email=email).first()
    if pendente is None:
        return jsonify(REENVIO_RESPOSTA), 200

    espera = (
        _como_utc(pendente.enviado_em)
        + CODIGO_CADASTRO_INTERVALO_REENVIO
        - _agora()
    )
    if espera > timedelta(0):
        segundos = int(espera.total_seconds()) + 1
        return jsonify({
            "erro": f"Aguarde {segundos} segundos para pedir outro código.",
            "aguardar_segundos": segundos,
        }), 429

    codigo = _novo_codigo(pendente)
    db.session.commit()
    try:
        _enviar_codigo_cadastro(email, pendente.nome, codigo)
    except Exception:
        _registrar_falha_envio_codigo()
        return _falha_envio_codigo()

    return jsonify(REENVIO_RESPOSTA), 200


# Login público
def _chave_login_por_email():
    dados = request.get_json(silent=True)
    email = dados.get("email") if isinstance(dados, dict) else None
    if isinstance(email, str) and email.strip():
        return "login:" + email.strip().lower()[:150]
    return get_remote_address()


@auth_bp.route("/api/login", methods=["POST"])
@limiter.limit("10 per minute")
@limiter.limit("8 per 15 minutes", key_func=_chave_login_por_email)
def login():
    dados = request.get_json(silent=True)

    if not isinstance(dados, dict):
        return jsonify({"erro": "Envie os dados em formato JSON."}), 400

    email = dados.get("email")
    senha = dados.get("senha")

    if not isinstance(email, str) or not isinstance(senha, str):
        return jsonify({"erro": "Informe email e senha."}), 400

    estudante = Estudante.query.filter_by(
        email=email.strip().lower()
    ).first()

    if (
        not estudante
        or estudante.is_deleted
        or not estudante.verificar_senha(senha)
    ):
        return jsonify({
            "erro": "Email ou senha incorretos."
        }), 401

    if email_configurado_como_admin(estudante.email) and not estudante.is_admin:
        estudante.is_admin = True
    resposta = _resposta_de_login(estudante)
    db.session.commit()
    return jsonify(resposta), 200


@auth_bp.route("/api/sessao/atividade", methods=["POST"])
@jwt_required()
def registrar_atividade_sessao():
    expira_em = datetime.fromtimestamp(get_jwt()["exp"], timezone.utc)
    resposta = {"mensagem": "Atividade registrada."}
    if expira_em - datetime.now(timezone.utc) < timedelta(hours=4):
        estudante = db.session.get(Estudante, int(get_jwt_identity()))
        if estudante is None or estudante.is_deleted:
            return jsonify({"erro": "Estudante não encontrado."}), 404
        resposta["token"] = token_da_sessao(estudante, get_jwt()["sid"])
    return jsonify(resposta), 200


@auth_bp.post("/api/sessao/sair")
@jwt_required(skip_revocation_check=True)
def sair():
    sessao_id = get_jwt().get("sid")
    if isinstance(sessao_id, str):
        encerrar_sessao(sessao_id, int(get_jwt_identity()))
    return "", 204


# Perfil protegido: exige token JWT
@auth_bp.route("/api/perfil", methods=["GET"])
@jwt_required()
def perfil():
    estudante_id = get_jwt_identity()

    estudante = db.session.get(
        Estudante, int(estudante_id)
    )

    if not estudante or estudante.is_deleted:
        return jsonify({
            "erro": "Estudante não encontrado."
        }), 404

    return jsonify({
        "id": estudante.id,
        "nome": estudante.nome,
        "email": estudante.email,
        "is_admin": tem_acesso_ao_painel(estudante),
        "can_use_personal_theme": estudante_pode_usar_tema_pessoal(estudante),
        "extra_themes": temas_extras_do_estudante(estudante),
        "aceita_avisos": estudante.aceita_avisos,
    }), 200


@auth_bp.route("/api/password/forgot", methods=["POST"])
@auth_bp.route("/api/senha/recuperar", methods=["POST"])
@limiter.limit("3 per hour")
def solicitar_redefinicao_senha():
    dados = request.get_json(silent=True)
    email = dados.get("email") if isinstance(dados, dict) else None
    if not isinstance(email, str) or not email.strip():
        return jsonify(RESET_REQUEST_RESPONSE), 200

    email = email.strip().lower()
    estudante = Estudante.query.filter_by(email=email).first()
    if not estudante or estudante.is_deleted:
        return jsonify(RESET_REQUEST_RESPONSE), 200

    try:
        _enviar_email_redefinicao(
            estudante.email,
            _token_de_redefinicao(estudante),
        )
    except Exception:
        current_app.logger.exception(
            "Falha ao enviar email de redefinição de senha. "
            "Verifique BREVO_API_KEY (ou SMTP_HOST, SMTP_PORT, "
            "SMTP_USERNAME, SMTP_PASSWORD, SMTP_USE_TLS), MAIL_FROM "
            "e FRONTEND_URL."
        )

    return jsonify(RESET_REQUEST_RESPONSE), 200


@auth_bp.route("/api/password/reset", methods=["POST"])
@auth_bp.route("/api/senha/redefinir", methods=["POST"])
@limiter.limit("10 per hour")
def redefinir_senha():
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({"erro": "Informe token e nova senha."}), 400

    token = dados.get("token")
    senha = dados.get("senha")
    if not isinstance(token, str) or not token:
        return jsonify({"erro": "Token inválido ou expirado."}), 400
    erro_senha = erro_de_senha(senha)
    if erro_senha:
        return jsonify({"erro": erro_senha}), 400

    try:
        conteudo = _serializador_redefinicao().loads(
            token,
            max_age=RESET_TOKEN_MAX_AGE,
        )
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "Token inválido ou expirado."}), 400

    if not isinstance(conteudo, dict):
        return jsonify({"erro": "Token inválido ou expirado."}), 400
    estudante_id = conteudo.get("estudante_id")
    auth_version = conteudo.get("auth_version")
    if type(estudante_id) is not int or type(auth_version) is not int:
        return jsonify({"erro": "Token inválido ou expirado."}), 400

    estudante = db.session.get(Estudante, estudante_id)
    if (
        not estudante
        or estudante.is_deleted
        or estudante.auth_version != auth_version
    ):
        return jsonify({"erro": "Token inválido ou expirado."}), 400

    atualizado = db.session.execute(
        update(Estudante)
        .where(
            Estudante.id == estudante.id,
            Estudante.auth_version == auth_version,
            Estudante.is_deleted.is_(False),
        )
        .values(
            senha_hash=generate_password_hash(senha),
            auth_version=Estudante.auth_version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    if atualizado.rowcount != 1:
        db.session.rollback()
        return jsonify({"erro": "Token inválido ou expirado."}), 400
    db.session.commit()
    return jsonify({
        "mensagem": "Senha redefinida com sucesso. Faça login novamente."
    }), 200


@auth_bp.route("/api/perfil", methods=["PATCH"])
@jwt_required()
@limiter.limit("30 per hour", key_func=get_jwt_identity)
def editar_perfil():
    dados = request.get_json(silent=True)
    campos_permitidos = {"nome", "senha_atual", "nova_senha", "aceita_avisos"}
    if not isinstance(dados, dict) or not dados:
        return jsonify({"erro": "Informe os dados do perfil em formato JSON."}), 400
    if not set(dados).issubset(campos_permitidos):
        return jsonify({"erro": "A solicitação contém campos não permitidos."}), 400
    if not ({"nome", "nova_senha", "aceita_avisos"} & set(dados)):
        return jsonify({"erro": "Informe ao menos um dado para atualizar."}), 400
    # Trocar só o nome não mexe no acesso à conta, então não pede senha
    # (e também funciona para quem entrou com o Google e não tem senha).
    muda_acesso = "nova_senha" in dados
    if muda_acesso and "senha_atual" not in dados:
        return jsonify({
            "erro": "Informe a senha atual para alterar a senha."
        }), 400
    if "senha_atual" in dados and (
        not isinstance(dados["senha_atual"], str) or len(dados["senha_atual"]) > 128
    ):
        return jsonify({"erro": "Senha atual incorreta."}), 401

    estudante = db.session.get(Estudante, int(get_jwt_identity()))
    if not estudante or estudante.is_deleted:
        return jsonify({"erro": "Estudante não encontrado."}), 404
    if "senha_atual" in dados and not estudante.verificar_senha(
        dados["senha_atual"]
    ):
        return jsonify({"erro": "Senha atual incorreta."}), 401

    if "aceita_avisos" in dados:
        if not isinstance(dados["aceita_avisos"], bool):
            return jsonify({"erro": "Preferência de avisos inválida."}), 400
        estudante.aceita_avisos = dados["aceita_avisos"]

    if "nome" in dados:
        nome = dados["nome"]
        if (
            not isinstance(nome, str)
            or not nome.strip()
            or len(nome.strip()) > 120
        ):
            return jsonify({
                "erro": "Informe um nome válido de até 120 caracteres."
            }), 400
        estudante.nome = nome.strip()

    if "nova_senha" in dados:
        senha = dados["nova_senha"]
        erro_senha = erro_de_senha(senha)
        if erro_senha:
            return jsonify({"erro": erro_senha}), 400
        atualizado = db.session.execute(update(Estudante).where(
            Estudante.id == estudante.id, Estudante.auth_version == get_jwt()["auth_version"],
            Estudante.is_deleted.is_(False),
        ).values(
            senha_hash=generate_password_hash(senha), auth_version=Estudante.auth_version + 1,
        ).execution_options(synchronize_session=False)).rowcount
        if not atualizado:
            db.session.rollback()
            return jsonify({"erro": "A sessão mudou. Entre novamente para continuar."}), 409

    estudante.last_activity_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Este email já está cadastrado."}), 409

    return jsonify({
        "estudante": {
            "id": estudante.id,
            "nome": estudante.nome,
            "email": estudante.email,
            "is_admin": tem_acesso_ao_painel(estudante),
            "aceita_avisos": estudante.aceita_avisos,
        },
        "token": token_da_sessao(estudante, get_jwt()["sid"]),
    }), 200


def _hash_troca_email(pendente, codigo):
    dados = f"troca-email:{pendente.estudante_id}:{pendente.sessao_id}:{pendente.email}:{codigo}"
    return hmac.new(current_app.config["JWT_SECRET_KEY"].encode(), dados.encode(), hashlib.sha256).hexdigest()


def _erro_novo_email(estudante, email):
    if email_configurado_como_admin(email) or email_configurado_como_admin(estudante.email):
        return jsonify({"erro": "Endereços administrativos não podem ser alterados por aqui."}), 403
    if Estudante.query.filter_by(email=email).first() is not None:
        return jsonify({"erro": "Este email já está cadastrado."}), 409
    return None


@auth_bp.post("/api/perfil/email")
@jwt_required()
@limiter.limit("5 per hour", key_func=get_jwt_identity)
def iniciar_troca_email():
    dados = request.get_json(silent=True)
    email = dados.get("email") if isinstance(dados, dict) else None
    senha = dados.get("senha_atual") if isinstance(dados, dict) else None
    if not email_valido(email):
        return jsonify({"erro": "Informe um email válido."}), 400
    estudante = db.session.get(Estudante, int(get_jwt_identity()))
    if not isinstance(senha, str) or len(senha) > 128 or not estudante.verificar_senha(senha):
        return jsonify({"erro": "Senha atual incorreta."}), 401

    email = email.strip().lower()
    erro = _erro_novo_email(estudante, email)
    if erro:
        return erro
    agora = _agora()
    TrocaEmailPendente.query.filter(TrocaEmailPendente.expira_em <= agora).delete(
        synchronize_session=False,
    )
    pendente = TrocaEmailPendente(
        estudante_id=estudante.id, email=email, sessao_id=get_jwt()["sid"],
        auth_version=estudante.auth_version, tentativas=0, expira_em=agora + timedelta(minutes=15),
    )
    codigo = f"{secrets.randbelow(10**6):06d}"
    pendente.codigo_hash = _hash_troca_email(pendente, codigo)
    try:
        db.session.merge(pendente)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Já existe uma solicitação em andamento. Tente novamente."}), 409

    try:
        enviar_email(email, "Confirme seu novo email no Simu OAB",
                     f"Seu código é {codigo}. Ele é válido por 15 minutos.")
    except (OSError, RuntimeError):
        current_app.logger.exception("Falha ao enviar confirmação de troca de email.")
        return jsonify({"erro": "Não foi possível enviar o código. Tente novamente."}), 503
    return jsonify({"email": email}), 202


@auth_bp.post("/api/perfil/email/confirmar")
@jwt_required()
@limiter.limit("15 per hour", key_func=get_jwt_identity)
def confirmar_troca_email():
    dados = request.get_json(silent=True)
    codigo = dados.get("codigo") if isinstance(dados, dict) else None
    estudante = db.session.get(Estudante, int(get_jwt_identity()))
    pendente = db.session.get(TrocaEmailPendente, estudante.id)
    sessao_id = get_jwt()["sid"]
    invalido = {"erro": "Código inválido ou expirado. Confira ou solicite outro."}
    if (not isinstance(codigo, str) or len(codigo) != 6 or not codigo.isascii()
            or not codigo.isdigit() or not pendente or pendente.sessao_id != sessao_id
            or pendente.auth_version != estudante.auth_version):
        return jsonify(invalido), 400

    desafio = (
        TrocaEmailPendente.estudante_id == estudante.id,
        TrocaEmailPendente.codigo_hash == pendente.codigo_hash,
        TrocaEmailPendente.expira_em > _agora(),
        TrocaEmailPendente.tentativas < 5,
    )
    if not hmac.compare_digest(pendente.codigo_hash, _hash_troca_email(pendente, codigo)):
        db.session.execute(update(TrocaEmailPendente).where(*desafio).values(
            tentativas=TrocaEmailPendente.tentativas + 1,
        ).execution_options(synchronize_session=False))
        db.session.commit()
        return jsonify(invalido), 400

    email = pendente.email
    erro = _erro_novo_email(estudante, email)
    if erro:
        return erro
    try:
        consumido = db.session.execute(delete(TrocaEmailPendente).where(
            *desafio,
        ).execution_options(synchronize_session=False)).rowcount
        if not consumido:
            return jsonify(invalido), 400
        atualizado = db.session.execute(update(Estudante).where(
            Estudante.id == estudante.id, Estudante.auth_version == pendente.auth_version,
            Estudante.is_deleted.is_(False),
        ).values(email=email, auth_version=Estudante.auth_version + 1)).rowcount
        if not atualizado:
            db.session.rollback()
            return jsonify(invalido), 400
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Este email já está cadastrado."}), 409
    return jsonify({"email": email, "token": token_da_sessao(estudante, sessao_id)}), 200


# Login com Google
# O front (Google Identity Services) entrega um ID token assinado pelo Google.
# Aqui conferimos a assinatura, o destinatário (nosso ID de cliente) e se o
# Google confirmou o email. Quem entra assim não precisa confirmar o email
# por código, porque o Google já fez isso.
GOOGLE_INDISPONIVEL = {"erro": "O login com Google não está disponível no momento."}
GOOGLE_INVALIDO = {"erro": "Não foi possível entrar com o Google. Tente novamente."}


def _ids_de_cliente_google():
    return [
        item.strip()
        for item in os.getenv("GOOGLE_CLIENT_ID", "").split(",")
        if item.strip()
    ]


def _verificar_token_google(credencial, ids_de_cliente):
    """Devolve os dados do token ou levanta ValueError se ele for inválido.

    Falhas de rede ao buscar as chaves do Google sobem como TransportError.
    """
    from google.auth import exceptions
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        return id_token.verify_oauth2_token(
            credencial,
            google_requests.Request(),
            audience=ids_de_cliente,
            clock_skew_in_seconds=10,
        )
    except exceptions.TransportError:
        raise
    except exceptions.GoogleAuthError as erro:
        # Ex.: emissor diferente de accounts.google.com.
        raise ValueError(str(erro)) from erro


def _resposta_de_login(estudante):
    token = iniciar_sessao(estudante)
    return {
        "mensagem": "Login aprovado",
        "token": token,
        "estudante": {
            "id": estudante.id,
            "nome": estudante.nome,
        },
        "is_admin": tem_acesso_ao_painel(estudante),
        "can_use_personal_theme": estudante_pode_usar_tema_pessoal(estudante),
        "extra_themes": temas_extras_do_estudante(estudante),
    }


@auth_bp.route("/api/login/google", methods=["POST"])
@limiter.limit("10 per minute")
def login_google():
    ids_de_cliente = _ids_de_cliente_google()
    if not ids_de_cliente:
        return jsonify(GOOGLE_INDISPONIVEL), 503

    dados = request.get_json(silent=True)
    credencial = dados.get("credential") if isinstance(dados, dict) else None
    if not isinstance(credencial, str) or not credencial or len(credencial) > 4096:
        return jsonify(GOOGLE_INVALIDO), 400

    try:
        info = _verificar_token_google(credencial, ids_de_cliente)
    except ValueError:
        return jsonify(GOOGLE_INVALIDO), 401
    except Exception:
        # Falha ao buscar as chaves públicas do Google (rede, proxy...).
        current_app.logger.exception("Falha ao validar o token do Google.")
        return jsonify(GOOGLE_INDISPONIVEL), 503

    sub = info.get("sub")
    email = info.get("email")
    if (
        not isinstance(sub, str) or not sub
        or not isinstance(email, str)
        or info.get("email_verified") is not True
    ):
        return jsonify({
            "erro": "Sua conta Google não tem um email confirmado."
        }), 401
    email = email.strip().lower()
    if len(email) > 150 or not email_valido(email):
        return jsonify({"erro": "Este email não pode ser usado no site."}), 400

    estudante = Estudante.query.filter_by(google_sub=sub).first()
    if estudante is None:
        dominio_google = info.get("hd")
        if not (email.endswith("@gmail.com") or (
            isinstance(dominio_google, str) and dominio_google.strip()
        )):
            return jsonify({
                "erro": "Entre com email e senha ou cadastre-se usando o código enviado ao seu email."
            }), 403
        estudante = Estudante.query.filter_by(email=email).first()
        if estudante is not None:
            if estudante.google_sub and estudante.google_sub != sub:
                return jsonify({
                    "erro": "Este email já está ligado a outra conta Google."
                }), 409
            estudante.google_sub = sub

    if estudante is not None and estudante.is_deleted:
        return jsonify({"erro": "Esta conta foi excluída."}), 403

    if estudante is None:
        nome = info.get("name") if isinstance(info.get("name"), str) else ""
        nome = nome.strip()[:120] or email.split("@")[0][:120]
        estudante = Estudante(nome=nome, email=email, google_sub=sub)
        # Conta sem senha conhecida; a pessoa pode criar uma em
        # "Esqueci minha senha" se quiser entrar também por email e senha.
        estudante.set_senha(secrets.token_urlsafe(32))
        db.session.add(estudante)

    if email_configurado_como_admin(estudante.email) and not estudante.is_admin:
        estudante.is_admin = True
    try:
        db.session.flush()
        resposta = _resposta_de_login(estudante)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(GOOGLE_INVALIDO), 409

    return jsonify(resposta), 200
