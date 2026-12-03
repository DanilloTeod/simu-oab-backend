import os
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.date_utils import isoformat_utc
from app.models import Apoiador, Cargo, Estudante, Presenca, RespostaRevisao, ResultadoSimulado
from app.idempotencia import apagar_envios
from app.temas import TEMAS_EXTRAS, normalizar_temas
from app.permissoes import (
    acesso,
    areas_do_estudante,
    eh_owner,
    emails_owner,
    exigir_acesso,
    exigir_owner,
    papel,
    pode_gerenciar_conta,
    tem_acesso_ao_painel,
)
from app.validators import email_valido, erro_de_senha
from app.extensions import limiter


admin_bp = Blueprint("admin", __name__)
# O front manda a presença a cada 2 minutos (só com a aba visível e o aluno
# ativo). A janela de 5 minutos tolera um envio atrasado sem "piscar" o contador.
ONLINE_WINDOW = timedelta(minutes=5)
# O que fazer com os simulados ao excluir uma conta (?simulados=...).
DESTINOS_SIMULADOS = {"manter", "apagar"}


def nome_conta_excluida(estudante_id):
    """Apelido que substitui o nome de quem teve a conta excluída."""
    return f"userdeleted{estudante_id}"
PRESENCE_RETENTION = timedelta(days=1)
# Apagar presenças antigas é uma escrita extra; basta fazer de vez em quando.
PRESENCE_CLEANUP_INTERVAL = timedelta(minutes=10)
_ultima_limpeza_presenca = None


def limpar_presencas_antigas(agora):
    """Apaga presenças com mais de um dia, no máximo a cada 10 minutos.

    Não faz commit. Devolve True quando a limpeza rodou.
    """
    global _ultima_limpeza_presenca
    if (
        _ultima_limpeza_presenca is not None
        and agora - _ultima_limpeza_presenca < PRESENCE_CLEANUP_INTERVAL
    ):
        return False
    _ultima_limpeza_presenca = agora
    db.session.query(Presenca).filter(
        Presenca.ultima_atividade < agora - PRESENCE_RETENTION
    ).delete(synchronize_session=False)
    return True


def apagar_historico(estudante_id):
    """Apaga de vez os simulados e as respostas do "revisar erros".

    As estatísticas, o gráfico de evolução e a lista de erros para revisar
    são calculados a partir dessas duas tabelas, então somem junto.
    Devolve quantas linhas foram apagadas de cada uma. Não faz commit.
    """
    simulados = ResultadoSimulado.query.filter_by(
        estudante_id=estudante_id
    ).delete(synchronize_session=False)
    revisoes = RespostaRevisao.query.filter_by(
        estudante_id=estudante_id
    ).delete(synchronize_session=False)
    # As chaves de reenvio guardam uma cópia da resposta do salvar.
    apagar_envios(estudante_id)
    return simulados, revisoes


def excluir_conta(estudante, apagar_simulados, guardar_identificacao=False):
    """Tira nome, email e acesso da conta. Não faz commit.

    A linha do estudante continua (marcada como excluída) para que o id
    nunca seja reaproveitado por outra conta e os tokens antigos sigam
    recusados. Sem apagar_simulados, os simulados ficam ligados ao apelido
    userdeleted<id>.

    Com guardar_identificacao, o nome e o email antigos ficam guardados à
    parte (só o painel admin mostra). Usado apenas quando o administrador
    exclui mantendo os simulados; quando o próprio aluno se exclui, nada
    que o identifique é guardado.
    """
    if guardar_identificacao:
        estudante.nome_original = estudante.nome
        estudante.email_original = estudante.email
    else:
        estudante.nome_original = None
        estudante.email_original = None
        # Avisos de apoio via Pix também identificam a pessoa (LGPD).
        Apoiador.query.filter(
            (Apoiador.estudante_id == estudante.id)
            | (Apoiador.email == estudante.email.lower())
        ).delete(synchronize_session=False)
    db.session.query(Presenca).filter_by(
        estudante_id=estudante.id
    ).update({"estudante_id": None}, synchronize_session=False)
    if apagar_simulados:
        apagar_historico(estudante.id)
    else:
        apagar_envios(estudante.id)
    estudante.nome = nome_conta_excluida(estudante.id)
    estudante.email = f"excluida-{estudante.id}@invalid.invalid"
    estudante.google_sub = None
    estudante.is_admin = False
    estudante.cargo_id = None
    estudante.is_deleted = True
    estudante.temas_extras = None
    estudante.set_senha(secrets.token_urlsafe(32))


def conta_protegida(estudante):
    """Motivo para não excluir a conta, ou None se puder excluir."""
    if eh_owner(estudante) and estudante.email.strip().lower() in emails_owner():
        return "Contas de owner não podem ser excluídas."
    if email_inicial_admin(estudante.email):
        return "Remova este email de ADMIN_EMAILS antes de excluir a conta."
    if estudante.is_admin:
        total_administradores = Estudante.query.filter(
            Estudante.is_admin.is_(True),
            Estudante.is_deleted.is_(False),
        ).count()
        if total_administradores <= 1:
            return "Não é possível excluir o último administrador."
    return None


def email_inicial_admin(email):
    emails = {
        item.strip().lower()
        for item in os.getenv("ADMIN_EMAILS", "").split(",")
        if item.strip()
    }
    return email.strip().lower() in emails


def email_reservado_para_painel(email):
    """Email que dá acesso ao painel só por estar no servidor (ADMIN_EMAILS/OWNER_EMAILS)."""
    return email_inicial_admin(email) or email.strip().lower() in emails_owner()


ERRO_EMAIL_RESERVADO = (
    "Este email dá acesso ao painel pelo servidor. Só os owners podem usá-lo."
)


def estudante_atual():
    identidade = get_jwt_identity()
    try:
        return db.session.get(Estudante, int(identidade))
    except (TypeError, ValueError):
        return None


def exigir_admin(area=None):
    """Atalho para app.permissoes.exigir_acesso (área do painel opcional)."""
    return exigir_acesso(area)


def _sem_permissao_para(ator, alvo):
    if pode_gerenciar_conta(ator, alvo):
        return None
    return jsonify({
        "erro": "Só os owners podem mexer em contas com acesso ao painel."
    }), 403


@admin_bp.route("/api/presenca", methods=["POST"])
@limiter.limit("20 per minute")
@jwt_required(optional=True)
def registrar_presenca():
    dados = request.get_json(silent=True)
    session_id = dados.get("session_id") if isinstance(dados, dict) else None
    if not isinstance(session_id, str):
        return jsonify({"erro": "Informe um identificador de sessão válido."}), 400

    try:
        session_id = str(UUID(session_id))
    except ValueError:
        return jsonify({"erro": "Informe um identificador de sessão válido."}), 400

    estudante_id = None
    identidade = get_jwt_identity()
    if identidade is not None:
        try:
            estudante_id = int(identidade)
        except (TypeError, ValueError):
            return jsonify({"erro": "Token de estudante inválido."}), 401

    agora = datetime.now(timezone.utc)
    presenca = db.session.get(Presenca, session_id)
    if presenca is None:
        presenca = Presenca(session_id=session_id)
        db.session.add(presenca)

    presenca.estudante_id = estudante_id
    presenca.ultima_atividade = agora
    limpar_presencas_antigas(agora)
    db.session.commit()

    ativas = Presenca.ultima_atividade >= agora - ONLINE_WINDOW
    alunos_online = db.session.query(
        db.func.count(db.distinct(Presenca.estudante_id))
    ).filter(ativas, Presenca.estudante_id.isnot(None)).scalar() or 0
    anonimos_online = db.session.query(db.func.count()).select_from(
        Presenca
    ).filter(ativas, Presenca.estudante_id.is_(None)).scalar() or 0

    return jsonify({
        "mensagem": "Presença atualizada.",
        "online_students": alunos_online,
        "online_anonymous": anonimos_online,
        "online_total": alunos_online + anonimos_online,
    }), 200


@admin_bp.route("/api/admin/dashboard", methods=["GET"])
@jwt_required()
def dashboard_admin():
    ator, erro = exigir_admin()
    if erro:
        return erro
    areas = set(areas_do_estudante(ator))
    ve_alunos = "alunos" in areas

    agora = datetime.now(timezone.utc)
    limite_online = agora - ONLINE_WINDOW
    presencas_ativas = Presenca.query.filter(
        Presenca.ultima_atividade >= limite_online
    ).all()
    presencas_por_estudante = {}
    for presenca in presencas_ativas:
        if presenca.estudante_id is None:
            continue
        anterior = presencas_por_estudante.get(presenca.estudante_id)
        if anterior is None or presenca.ultima_atividade > anterior:
            presencas_por_estudante[presenca.estudante_id] = (
                presenca.ultima_atividade
            )
    anonimos_online = sum(
        presenca.estudante_id is None for presenca in presencas_ativas
    )

    estudantes = (
        Estudante.query
        .filter(Estudante.is_deleted.is_(False))
        .order_by(Estudante.nome.asc())
        .all()
    )
    simulados = (
        ResultadoSimulado.query
        .order_by(ResultadoSimulado.data_envio.desc())
        .all()
    )
    simulados_por_estudante = {}
    for simulado in simulados:
        simulados_por_estudante.setdefault(simulado.estudante_id, []).append({
            "id": simulado.id,
            "edition": simulado.edicao_prova,
            "total_questions": simulado.questoes_totais,
            "score": simulado.questoes_corretas,
            "answers": simulado.respostas_marcadas,
            "submitted_at": isoformat_utc(simulado.data_envio),
        })

    def aluno(estudante):
        if not ve_alunos:
            # A aba Emails só precisa disto para escolher destinatários.
            return {
                "id": estudante.id,
                "name": estudante.nome,
                "email": estudante.email,
                "accepts_notices": estudante.aceita_avisos,
            }
        return {
            "id": estudante.id,
            "name": estudante.nome,
            "email": estudante.email,
            "is_admin": tem_acesso_ao_painel(estudante),
            "role": papel(estudante),
            "online": estudante.id in presencas_por_estudante,
            "extra_themes": normalizar_temas(estudante.temas_extras),
            "accepts_notices": estudante.aceita_avisos,
            "last_access": isoformat_utc(estudante.last_activity_at),
            "simulations": simulados_por_estudante.get(estudante.id, []),
        }

    resposta = {"access": acesso(ator)}
    if "visao_geral" in areas:
        resposta["summary"] = {
            "total_students": len(estudantes),
            "total_simulations": len(simulados),
            "online_students": len(presencas_por_estudante),
            "online_anonymous": anonimos_online,
            "online_total": len(presencas_por_estudante) + anonimos_online,
            "online_window_seconds": int(ONLINE_WINDOW.total_seconds()),
        }
        resposta["online_users"] = [
            {
                "id": estudante.id,
                "name": estudante.nome,
                "email": estudante.email,
                "is_admin": tem_acesso_ao_painel(estudante),
                "last_activity": isoformat_utc(
                    presencas_por_estudante[estudante.id]
                ),
            }
            for estudante in estudantes
            if estudante.id in presencas_por_estudante
        ]
    if "excluidas" in areas:
        # Todas as contas excluídas, com os simulados mantidos. O nome e o
        # email antigos só existem nas excluídas pelo admin com "manter".
        resposta["deleted_students"] = [
            {
                "id": estudante.id,
                "name": estudante.nome,
                "original_name": estudante.nome_original,
                "original_email": estudante.email_original,
                "simulations": simulados_por_estudante.get(estudante.id, []),
            }
            for estudante in (
                Estudante.query
                .filter(Estudante.is_deleted.is_(True))
                .order_by(Estudante.id.asc())
                .all()
            )
        ]
    if ve_alunos or "emails" in areas:
        resposta["students"] = [aluno(estudante) for estudante in estudantes]
    return jsonify(resposta), 200


@admin_bp.route("/api/admin/users", methods=["POST"])
@jwt_required()
def criar_usuario_admin():
    ator, erro = exigir_admin("nova_conta")
    if erro:
        return erro

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({"erro": "Envie os dados em formato JSON."}), 400

    nome = dados.get("nome")
    email = dados.get("email")
    senha = dados.get("senha")
    is_admin = dados.get("is_admin", False)
    if not all(
        isinstance(campo, str) and campo.strip()
        for campo in (nome, email, senha)
    ):
        return jsonify({"erro": "Preencha nome, email e senha."}), 400
    if not isinstance(is_admin, bool):
        return jsonify({"erro": "A permissão de administrador é inválida."}), 400
    if is_admin and not eh_owner(ator):
        return jsonify({
            "erro": "Só os owners podem criar contas de administrador."
        }), 403

    nome = nome.strip()
    email = email.strip().lower()
    if len(nome) > 120 or not email_valido(email):
        return jsonify({"erro": "Informe um nome e email válidos."}), 400
    erro_senha = erro_de_senha(senha)
    if erro_senha:
        return jsonify({"erro": erro_senha}), 400
    if Estudante.query.filter_by(email=email).first():
        return jsonify({"erro": "Este email já está cadastrado."}), 409
    if email_reservado_para_painel(email) and not eh_owner(ator):
        return jsonify({"erro": ERRO_EMAIL_RESERVADO}), 403

    estudante = Estudante(
        nome=nome,
        email=email,
        is_admin=is_admin,
    )
    estudante.set_senha(senha)
    db.session.add(estudante)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Este email já está cadastrado."}), 409

    return jsonify({
        "mensagem": "Conta criada com sucesso.",
        "user": {
            "id": estudante.id,
            "name": estudante.nome,
            "email": estudante.email,
            "is_admin": estudante.is_admin,
        },
    }), 201


@admin_bp.route("/api/admin/users/<int:estudante_id>/role", methods=["PATCH"])
@jwt_required()
def atualizar_permissao_usuario(estudante_id):
    ator, erro = exigir_owner()
    if erro:
        return erro

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        dados = {}
    # {"cargo": "aluno" | "admin" | <id do cargo>}; {"is_admin": bool} ainda vale.
    escolha = dados.get("cargo")
    if escolha is None and isinstance(dados.get("is_admin"), bool):
        escolha = "admin" if dados["is_admin"] else "aluno"
    cargo = None
    if isinstance(escolha, bool) or not (
        escolha in ("aluno", "admin") or isinstance(escolha, int)
    ):
        return jsonify({
            "erro": "Escolha aluno, admin ou o id de um cargo."
        }), 400
    if isinstance(escolha, int):
        cargo = db.session.get(Cargo, escolha)
        if cargo is None:
            return jsonify({"erro": "Cargo não encontrado."}), 404

    estudante = db.session.get(Estudante, estudante_id)
    if not estudante or estudante.is_deleted:
        return jsonify({"erro": "Conta não encontrada."}), 404

    if estudante.email.strip().lower() in emails_owner():
        return jsonify({
            "erro": "Owners são definidos no servidor (OWNER_EMAILS) e não mudam de cargo."
        }), 409

    deixa_de_ser_admin = estudante.is_admin and escolha != "admin"
    if deixa_de_ser_admin and email_inicial_admin(estudante.email):
        return jsonify({
            "erro": "Remova este email de ADMIN_EMAILS antes de retirar a permissão."
        }), 409
    if deixa_de_ser_admin:
        total_administradores = Estudante.query.filter(
            Estudante.is_admin.is_(True),
            Estudante.is_deleted.is_(False),
        ).count()
        if total_administradores <= 1:
            return jsonify({
                "erro": "Não é possível remover o último administrador."
            }), 409

    estudante.is_admin = escolha == "admin"
    estudante.cargo_id = cargo.id if cargo else None
    db.session.commit()
    return jsonify({
        "mensagem": "Cargo atualizado.",
        "is_admin": tem_acesso_ao_painel(estudante),
        "role": papel(estudante),
    }), 200


@admin_bp.route("/api/admin/users/<int:estudante_id>", methods=["DELETE"])
@jwt_required()
def excluir_usuario_admin(estudante_id):
    administrador, erro = exigir_admin("excluir_contas")
    if erro:
        return erro

    destino = request.args.get("simulados", "manter")
    if destino not in DESTINOS_SIMULADOS:
        return jsonify({
            "erro": "Escolha se os simulados serão mantidos ou apagados."
        }), 400

    if administrador.id == estudante_id:
        return jsonify({
            "erro": "Não é possível excluir a própria conta administrativa."
        }), 409

    estudante = db.session.get(Estudante, estudante_id)
    if not estudante or estudante.is_deleted:
        return jsonify({"erro": "Conta não encontrada."}), 404

    proibido = _sem_permissao_para(administrador, estudante)
    if proibido:
        return proibido
    motivo = conta_protegida(estudante)
    if motivo:
        return jsonify({"erro": motivo}), 409

    excluir_conta(
        estudante,
        apagar_simulados=destino == "apagar",
        guardar_identificacao=destino == "manter",
    )
    db.session.commit()

    if destino == "apagar":
        mensagem = "Conta excluída junto com todos os simulados e respostas."
    else:
        mensagem = (
            f"Conta excluída. Os simulados foram mantidos como "
            f"{estudante.nome}."
        )
    return jsonify({"mensagem": mensagem, "simulados": destino}), 200


@admin_bp.route("/api/admin/users/<int:estudante_id>/history", methods=["DELETE"])
@jwt_required()
def apagar_historico_usuario(estudante_id):
    """Apaga todo o histórico de simulados e questões, mantendo a conta."""
    ator, erro = exigir_admin("alunos")
    if erro:
        return erro

    estudante = db.session.get(Estudante, estudante_id)
    if not estudante:
        return jsonify({"erro": "Conta não encontrada."}), 404
    proibido = _sem_permissao_para(ator, estudante)
    if proibido:
        return proibido

    simulados, revisoes = apagar_historico(estudante.id)
    db.session.commit()

    return jsonify({
        "mensagem": "Histórico de simulados e questões apagado.",
        "simulados_apagados": simulados,
        "revisoes_apagadas": revisoes,
    }), 200


@admin_bp.route("/api/admin/users/<int:estudante_id>", methods=["PATCH"])
@jwt_required()
def editar_usuario_admin(estudante_id):
    ator, erro = exigir_admin("alunos")
    if erro:
        return erro

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict) or not dados:
        return jsonify({"erro": "Informe os dados da conta em formato JSON."}), 400
    if not set(dados).issubset({"nome", "email", "senha"}):
        return jsonify({"erro": "A solicitação contém campos não permitidos."}), 400

    estudante = db.session.get(Estudante, estudante_id)
    if not estudante or estudante.is_deleted:
        return jsonify({"erro": "Conta não encontrada."}), 404
    proibido = _sem_permissao_para(ator, estudante)
    if proibido:
        return proibido

    if "nome" in dados:
        nome = dados["nome"]
        if not isinstance(nome, str) or not nome.strip() or len(nome.strip()) > 120:
            return jsonify({"erro": "Informe um nome válido de até 120 caracteres."}), 400
        estudante.nome = nome.strip()

    if "email" in dados:
        email = dados["email"]
        if not email_valido(email):
            return jsonify({"erro": "Informe um email válido."}), 400
        email = email.strip().lower()
        duplicado = Estudante.query.filter(
            Estudante.email == email,
            Estudante.id != estudante.id,
        ).first()
        if duplicado:
            return jsonify({"erro": "Este email já está cadastrado."}), 409
        if (
            email != estudante.email
            and email_reservado_para_painel(email)
            and not eh_owner(ator)
        ):
            # Sem isto, um cargo com "Alunos" daria a uma conta comum o email
            # de um owner ainda sem cadastro e ela viraria owner.
            return jsonify({"erro": ERRO_EMAIL_RESERVADO}), 403
        estudante.email = email

    if "senha" in dados:
        senha = dados["senha"]
        erro_senha = erro_de_senha(senha)
        if erro_senha:
            return jsonify({"erro": erro_senha}), 400
        estudante.set_senha(senha)

    estudante.auth_version += 1
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"erro": "Este email já está cadastrado."}), 409

    return jsonify({
        "mensagem": "Dados da conta atualizados.",
        "user": {
            "id": estudante.id,
            "name": estudante.nome,
            "email": estudante.email,
        },
    }), 200


@admin_bp.route("/api/admin/users/<int:estudante_id>/themes", methods=["PUT"])
@jwt_required()
def atualizar_temas_usuario(estudante_id):
    _, erro = exigir_admin("alunos")
    if erro:
        return erro

    dados = request.get_json(silent=True)
    temas = dados.get("themes") if isinstance(dados, dict) else None
    if not isinstance(temas, list) or not all(
        isinstance(tema, str) for tema in temas
    ):
        return jsonify({"erro": "Informe themes como uma lista de temas."}), 400
    desconhecidos = sorted(set(temas) - set(TEMAS_EXTRAS))
    if desconhecidos:
        return jsonify({
            "erro": f"Tema desconhecido: {', '.join(desconhecidos)}."
        }), 400

    estudante = db.session.get(Estudante, estudante_id)
    if not estudante or estudante.is_deleted:
        return jsonify({"erro": "Conta não encontrada."}), 404

    estudante.temas_extras = normalizar_temas(temas)
    db.session.commit()
    return jsonify({
        "mensagem": "Temas atualizados.",
        "extra_themes": estudante.temas_extras,
    }), 200
