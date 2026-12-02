"""Idempotência: o mesmo envio repetido é salvo uma vez só.

Como funciona (o mesmo esquema de APIs de pagamento, como a da Stripe):

1. O front gera uma chave única (UUID) para cada envio e manda no header
   ``Idempotency-Key``. Se reenviar o mesmo simulado, manda a mesma chave.
2. Antes de salvar, a rota procura a chave em ``EnvioProcessado``. Se já
   existe, devolve a resposta guardada e não grava nada de novo.
3. Se não existe, a rota salva o simulado E a chave no mesmo commit. Ou os
   dois ficam no banco, ou nenhum (é uma transação só).
4. Se dois envios com a mesma chave chegarem juntos, o índice único
   (estudante_id, chave) faz o segundo commit falhar com IntegrityError. A
   rota desfaz e devolve a resposta do primeiro.

Sem o header, a rota funciona como antes (cada envio é um registro novo).
A chave é por aluno: a chave de uma pessoa nunca devolve dados de outra.
"""
import re
from datetime import datetime, timedelta, timezone

from flask import jsonify, request

from app.extensions import db
from app.models import EnvioProcessado

HEADER = "Idempotency-Key"
# UUID (36) ou qualquer texto simples de 8 a 64 caracteres.
_FORMATO = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# A fila do navegador desiste depois de alguns dias; 30 dias sobra.
RETENCAO = timedelta(days=30)


def chave_do_pedido():
    """Lê o header. Devolve (chave, erro); chave None quando não veio."""
    chave = request.headers.get(HEADER, "").strip()
    if not chave:
        return None, None
    if not _FORMATO.match(chave):
        return None, "Idempotency-Key inválida: use de 8 a 64 letras, números, '-' ou '_'."
    return chave, None


def resposta_guardada(estudante_id, chave):
    """A resposta da primeira vez que esta chave foi salva, ou None."""
    envio = EnvioProcessado.query.filter_by(
        estudante_id=estudante_id, chave=chave
    ).first()
    if envio is None:
        return None
    resposta = jsonify(envio.resposta)
    # Avisa quem chamou que nada novo foi gravado (útil para depurar).
    resposta.headers["Idempotent-Replayed"] = "true"
    return resposta, envio.status


def registrar_envio(estudante_id, chave, rota, corpo, status):
    """Adiciona a chave na sessão para entrar no MESMO commit do que foi salvo.

    Também apaga chaves com mais de 30 dias (usa o índice de criado_em).
    Não faz commit.
    """
    agora = datetime.now(timezone.utc)
    db.session.query(EnvioProcessado).filter(
        EnvioProcessado.criado_em < agora - RETENCAO
    ).delete(synchronize_session=False)
    db.session.add(EnvioProcessado(
        estudante_id=estudante_id,
        chave=chave,
        rota=rota,
        status=status,
        resposta=corpo,
        criado_em=agora,
    ))


def apagar_envios(estudante_id):
    """Apaga as chaves do aluno (junto com o histórico ou a conta). Não faz commit."""
    return EnvioProcessado.query.filter_by(
        estudante_id=estudante_id
    ).delete(synchronize_session=False)
