from math import ceil

from app.extensions import db, limiter # importa banco de dados
from flask_jwt_extended import jwt_required, get_jwt_identity # função que gera token jwt
from app.models import ResultadoSimulado
from app.date_utils import isoformat_utc
from app.validators import validar_simulado

from flask import Blueprint, request, jsonify, current_app # importa blueprint (planta baixa)
                                            # agrupa rotas do mesmo assunto

simulados_bp = Blueprint('simulados', __name__)

@simulados_bp.route('/api/simulados/salvar', methods=['POST'])
@jwt_required() # Para salvar, preciso verificar se o aluno esta logado
@limiter.limit("30 per hour")
def salvar_simulado():

    dados = request.get_json(silent=True)

    # verificar quem é o estudante logado pelo token
    estudante_logado_id = int(get_jwt_identity())

    campos, erro = validar_simulado(dados)
    if erro:
        return jsonify({"erro": erro}), 400

    try:
        dados_simulado = ResultadoSimulado(
            estudante_id=estudante_logado_id,
            edicao_prova=campos["edicao_prova"],
            questoes_totais=campos["questoes_totais"],
            questoes_corretas=campos["questoes_corretas"],
            respostas_marcadas=campos["respostas_marcadas"],
        )
        db.session.add(dados_simulado) # coloca na fila de salvamentos do db
        db.session.commit()
        return jsonify({"mensagem": "Simulado salvo com sucesso!",
                        "resultado_id": dados_simulado.id,
                        "score": dados_simulado.questoes_corretas,
                        "total_questions": dados_simulado.questoes_totais,
                        "answers": dados_simulado.respostas_marcadas,
                        }), 201

    except Exception:
        db.session.rollback() # Desfaz tudo que estava na fila, caso dê algo errado
        current_app.logger.exception("Falha ao salvar o simulado.")
        return jsonify({"erro": "Falha ao salvar o simulado."}), 500

@simulados_bp.route('/api/simulados/historico', methods=['GET'])
@jwt_required()
def historico():
    estudante_id_logado = int(get_jwt_identity())
    try:
        pagina = int(request.args.get("page", "1"))
        por_pagina = int(request.args.get("per_page", "20"))
    except ValueError:
        return jsonify({"erro": "Os parâmetros de paginação devem ser inteiros."}), 400
    if pagina < 1 or por_pagina < 1 or por_pagina > 100:
        return jsonify({
            "erro": "page deve ser positivo e per_page deve estar entre 1 e 100."
        }), 400

    consulta = (
        ResultadoSimulado.query
        .filter_by(estudante_id=estudante_id_logado)
    )
    total = consulta.count()
    simulados_estudante = (
        consulta
        .order_by(
            ResultadoSimulado.data_envio.desc(),
            ResultadoSimulado.id.desc(),
        )
        .offset((pagina - 1) * por_pagina)
        .limit(por_pagina)
        .all()
    )

    historico_serializado = [
        {
            "id": simulado.id,
            "edition": simulado.edicao_prova,
            "total_questions": simulado.questoes_totais,
            "score": simulado.questoes_corretas,
            "answers": simulado.respostas_marcadas,
            "submitted_at": isoformat_utc(simulado.data_envio),
        }
        for simulado in simulados_estudante
    ]

    resposta = jsonify(historico_serializado)
    resposta.headers["X-Total-Count"] = str(total)
    resposta.headers["X-Page"] = str(pagina)
    resposta.headers["X-Per-Page"] = str(por_pagina)
    resposta.headers["X-Total-Pages"] = str(ceil(total / por_pagina))
    return resposta, 200


MAX_PONTOS_EVOLUCAO = 20


@simulados_bp.route('/api/estatisticas', methods=['GET'])
@jwt_required()
def estatisticas():
    estudante_id = int(get_jwt_identity())
    simulados = (
        ResultadoSimulado.query
        .filter_by(estudante_id=estudante_id)
        .order_by(ResultadoSimulado.data_envio.asc(), ResultadoSimulado.id.asc())
        .all()
    )

    por_materia = {}
    evolucao = []
    questoes_resolvidas = 0
    acertos_totais = 0
    for simulado in simulados:
        respostas = (
            simulado.respostas_marcadas
            if isinstance(simulado.respostas_marcadas, list)
            else []
        )
        respondidas = 0
        corretas = 0
        for resposta in respostas:
            if not isinstance(resposta, dict):
                continue
            materia = str(resposta.get("subject") or "indefinida")
            acertou = resposta.get("is_correct") is True
            dados = por_materia.setdefault(materia, {"total": 0, "acertos": 0})
            dados["total"] += 1
            dados["acertos"] += acertou
            respondidas += 1
            corretas += acertou
        questoes_resolvidas += respondidas
        acertos_totais += corretas
        evolucao.append({
            "id": simulado.id,
            "edition": simulado.edicao_prova,
            "answered": respondidas,
            "total_questions": simulado.questoes_totais,
            "score": simulado.questoes_corretas,
            "percentage": (
                round(100 * simulado.questoes_corretas / simulado.questoes_totais, 1)
                if simulado.questoes_totais else 0
            ),
            "submitted_at": isoformat_utc(simulado.data_envio),
        })

    def percentual(acertos, total):
        return round(100 * acertos / total, 1) if total else 0

    return jsonify({
        "completed_simulations": len(simulados),
        "questions_answered": questoes_resolvidas,
        "correct_answers": acertos_totais,
        "overall_accuracy": percentual(acertos_totais, questoes_resolvidas),
        "subjects": sorted(
            (
                {
                    "subject": materia,
                    "answered": dados["total"],
                    "correct": dados["acertos"],
                    "accuracy": percentual(dados["acertos"], dados["total"]),
                }
                for materia, dados in por_materia.items()
            ),
            key=lambda item: (-item["accuracy"], item["subject"]),
        ),
        "evolution": evolucao[-MAX_PONTOS_EVOLUCAO:],
    }), 200
