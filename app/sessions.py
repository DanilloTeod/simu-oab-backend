from datetime import datetime, timedelta, timezone
from uuid import uuid4

from flask_jwt_extended import create_access_token
from sqlalchemy import update

from app.extensions import db
from app.models import Estudante, Sessao


INATIVIDADE = timedelta(hours=1)
INTERVALO_GRAVACAO = timedelta(minutes=1)
ROTAS_SEM_ATIVIDADE = {"/api/presenca", "/api/admin/dashboard", "/api/sessao/sair"}


def data_utc(data):
    return data if data.tzinfo is not None else data.replace(tzinfo=timezone.utc)


def token_da_sessao(estudante, sessao_id):
    return create_access_token(
        identity=str(estudante.id),
        additional_claims={"auth_version": estudante.auth_version, "sid": sessao_id},
    )


def iniciar_sessao(estudante):
    agora = datetime.now(timezone.utc)
    # Sessões inativas não voltam a ser válidas. A limpeza também remove
    # sessões encerradas sem precisar de uma tarefa periódica no deploy.
    Sessao.query.filter(Sessao.ultima_atividade <= agora - INATIVIDADE).delete(
        synchronize_session=False,
    )
    sessao_id = uuid4().hex
    estudante.last_activity_at = agora
    db.session.add(Sessao(id=sessao_id, estudante_id=estudante.id, ultima_atividade=agora))
    return token_da_sessao(estudante, sessao_id)


def coordenar_escrita_do_aluno(estudante_id, auth_version=None):
    """Serializa gravações do histórico com a exclusão da conta.

    O UPDATE sem mudança de valor também obtém o lock de escrita no SQLite.
    A versão, quando fornecida, confirma que o aluno continua ativo.
    """
    consulta = update(Estudante).where(Estudante.id == estudante_id)
    if auth_version is not None:
        consulta = consulta.where(
            Estudante.auth_version == auth_version,
            Estudante.is_deleted.is_(False),
        )
    return db.session.execute(
        consulta.values(is_deleted=Estudante.is_deleted)
        .execution_options(synchronize_session=False)
    ).rowcount == 1


def encerrar_sessao(sessao_id, estudante_id):
    Sessao.query.filter_by(id=sessao_id, estudante_id=estudante_id).delete(
        synchronize_session=False,
    )
    db.session.commit()


def sessao_revogada(payload, caminho):
    sessao_id = payload.get("sid")
    if not isinstance(sessao_id, str) or len(sessao_id) != 32:
        return True
    try:
        estudante_id = int(payload["sub"])
        versao = int(payload["auth_version"])
    except (KeyError, TypeError, ValueError):
        return True

    estudante = db.session.get(Estudante, estudante_id)
    sessao = db.session.get(Sessao, sessao_id)
    if (not estudante or estudante.is_deleted or estudante.auth_version != versao
            or not sessao or sessao.estudante_id != estudante_id):
        return True

    agora = datetime.now(timezone.utc)
    ultima_atividade = data_utc(sessao.ultima_atividade)
    if agora - ultima_atividade >= INATIVIDADE:
        return True
    if caminho not in ROTAS_SEM_ATIVIDADE and agora - ultima_atividade >= INTERVALO_GRAVACAO:
        atualizadas = db.session.execute(
            update(Sessao).where(
                Sessao.id == sessao_id, Sessao.ultima_atividade <= agora,
            ).values(ultima_atividade=agora).execution_options(synchronize_session=False)
        ).rowcount
        if atualizadas:
            db.session.execute(
                update(Estudante).where(
                    Estudante.id == estudante_id,
                    Estudante.auth_version == versao,
                    Estudante.last_activity_at <= agora,
                ).values(last_activity_at=agora).execution_options(synchronize_session=False)
            )
        db.session.commit()
        if not atualizadas:
            return db.session.get(Sessao, sessao_id) is None
    return False
