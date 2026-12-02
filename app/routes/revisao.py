"""Modo "revisar erros": refaz as questões que o aluno errou.

Uma questão (edição + número) fica pendente enquanto a tentativa mais
recente dela, somando simulados e revisões, estiver errada. Acertar na
revisão tira a questão da fila.
"""
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from app.date_utils import isoformat_utc
from app.extensions import db, limiter
from app.models import RespostaRevisao, ResultadoSimulado
from app.validators import validar_respostas_revisao
from app.idempotencia import chave_do_pedido, registrar_envio, resposta_guardada
from sqlalchemy.exc import IntegrityError

revisao_bp = Blueprint('revisao', __name__)

_DATA_MINIMA = datetime.min.replace(tzinfo=timezone.utc)


def _como_utc(valor):
    if valor is None:
        return _DATA_MINIMA
    if valor.tzinfo is None:
        return valor.replace(tzinfo=timezone.utc)
    return valor.astimezone(timezone.utc)


def _tentativas_do_aluno(estudante_id):
    """Todas as respostas do aluno em ordem cronológica.

    Cada item: (data, edição, question_id, matéria, alternativa, acertou).
    """
    tentativas = []
    simulados = ResultadoSimulado.query.filter_by(estudante_id=estudante_id).all()
    for simulado in simulados:
        respostas = simulado.respostas_marcadas
        if not isinstance(respostas, list):
            continue
        data = _como_utc(simulado.data_envio)
        for ordem, resposta in enumerate(respostas):
            if not isinstance(resposta, dict):
                continue
            question_id = resposta.get("question_id")
            if type(question_id) is not int:
                continue
            # No treino com várias edições, cada resposta guarda a sua.
            edicao = resposta.get("edition")
            if type(edicao) is not int:
                edicao = simulado.edicao_prova
            tentativas.append((
                (data, 0, simulado.id, ordem),
                edicao,
                question_id,
                str(resposta.get("subject") or "indefinida"),
                resposta.get("selected_option"),
                resposta.get("is_correct") is True,
            ))

    revisoes = RespostaRevisao.query.filter_by(estudante_id=estudante_id).all()
    for revisao in revisoes:
        tentativas.append((
            (_como_utc(revisao.data_envio), 1, revisao.id, 0),
            revisao.edicao_prova,
            revisao.question_id,
            revisao.materia,
            revisao.alternativa_marcada,
            revisao.acertou,
        ))

    tentativas.sort(key=lambda item: item[0])
    return tentativas


def _percentual(acertos, total):
    return round(100 * acertos / total, 1) if total else 0


@revisao_bp.route('/api/revisao/erros', methods=['GET'])
@jwt_required()
def erros_pendentes():
    estudante_id = int(get_jwt_identity())

    questoes = {}
    por_materia = {}
    for chave_ordem, edicao, question_id, materia, alternativa, acertou in (
        _tentativas_do_aluno(estudante_id)
    ):
        dados_materia = por_materia.setdefault(materia, {"total": 0, "acertos": 0})
        dados_materia["total"] += 1
        dados_materia["acertos"] += acertou

        questao = questoes.setdefault((edicao, question_id), {
            "edition": edicao,
            "question_id": question_id,
            "times_wrong": 0,
            "last_wrong_at": None,
            "_ultima_errada": _DATA_MINIMA,
        })
        questao["subject"] = materia
        questao["last_selected_option"] = alternativa
        questao["_pendente"] = not acertou
        if not acertou:
            questao["times_wrong"] += 1
            questao["_ultima_errada"] = chave_ordem[0]
            questao["last_wrong_at"] = isoformat_utc(chave_ordem[0])

    precisao = {
        materia: _percentual(dados["acertos"], dados["total"])
        for materia, dados in por_materia.items()
    }
    pendentes = [questao for questao in questoes.values() if questao["_pendente"]]
    # Prioriza as matérias mais fracas, depois as questões erradas mais vezes
    # e, por fim, os erros mais recentes.
    pendentes.sort(key=lambda questao: (
        precisao.get(questao["subject"], 0),
        -questao["times_wrong"],
        -questao["_ultima_errada"].timestamp(),
        questao["edition"],
        questao["question_id"],
    ))

    pendentes_por_materia = {}
    for questao in pendentes:
        pendentes_por_materia[questao["subject"]] = (
            pendentes_por_materia.get(questao["subject"], 0) + 1
        )

    return jsonify({
        "total_pending": len(pendentes),
        "subjects": sorted(
            (
                {
                    "subject": materia,
                    "pending": quantidade,
                    "accuracy": precisao.get(materia, 0),
                }
                for materia, quantidade in pendentes_por_materia.items()
            ),
            key=lambda item: (item["accuracy"], item["subject"]),
        ),
        "questions": [
            {
                chave: valor
                for chave, valor in questao.items()
                if not chave.startswith("_")
            }
            for questao in pendentes
        ],
    }), 200


@revisao_bp.route('/api/revisao/salvar', methods=['POST'])
@jwt_required()
@limiter.limit("60 per hour")
def salvar_revisao():
    estudante_id = int(get_jwt_identity())
    # Mesmo esquema do salvar simulado: ver app/idempotencia.py.
    chave, erro = chave_do_pedido()
    if erro:
        return jsonify({"erro": erro}), 400
    if chave:
        repetido = resposta_guardada(estudante_id, chave)
        if repetido:
            return repetido

    respostas, erro = validar_respostas_revisao(request.get_json(silent=True))
    if erro:
        return jsonify({"erro": erro}), 400

    acertos = sum(resposta["is_correct"] for resposta in respostas)
    corpo = {
        "mensagem": "Revisão salva com sucesso!",
        "answered": len(respostas),
        "correct": acertos,
    }
    try:
        agora = datetime.now(timezone.utc)
        db.session.add_all([
            RespostaRevisao(
                estudante_id=estudante_id,
                edicao_prova=resposta["edition"],
                question_id=resposta["question_id"],
                materia=resposta["subject"],
                alternativa_marcada=resposta["selected_option"],
                acertou=resposta["is_correct"],
                data_envio=agora,
            )
            for resposta in respostas
        ])
        if chave:
            registrar_envio(estudante_id, chave, "revisao/salvar", corpo, 201)
        db.session.commit()
    except IntegrityError:
        # Outro envio com a mesma chave salvou primeiro (chegaram juntos).
        db.session.rollback()
        repetido = chave and resposta_guardada(estudante_id, chave)
        if repetido:
            return repetido
        current_app.logger.exception("Falha ao salvar a revisão.")
        return jsonify({"erro": "Falha ao salvar a revisão."}), 500
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Falha ao salvar a revisão.")
        return jsonify({"erro": "Falha ao salvar a revisão."}), 500

    return jsonify(corpo), 201
