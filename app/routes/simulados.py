from math import ceil
from time import monotonic

from app.extensions import db, limiter # importa banco de dados
from flask_jwt_extended import jwt_required, get_jwt_identity # função que gera token jwt
from app.models import RespostaRevisao, ResultadoSimulado, SessaoInedita
from app.date_utils import isoformat_utc
from app.historico import com_origem_inedita, origem_inedita, serializar_simulado
from app.validators import validar_simulado
from app.idempotencia import chave_do_pedido, registrar_envio, resposta_guardada
from sqlalchemy.exc import IntegrityError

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

    # Chave de idempotência (ver app/idempotencia.py): o mesmo envio repetido
    # devolve a resposta da primeira vez em vez de criar um simulado duplicado.
    chave, erro = chave_do_pedido()
    if erro:
        return jsonify({"erro": erro}), 400
    if chave:
        repetido = resposta_guardada(estudante_logado_id, chave)
        if repetido:
            return repetido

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
        db.session.flush() # gera o id antes do commit, para a resposta guardada
        corpo = {"mensagem": "Simulado salvo com sucesso!",
                 "resultado_id": dados_simulado.id,
                 "score": dados_simulado.questoes_corretas,
                 "total_questions": dados_simulado.questoes_totais,
                 "answers": dados_simulado.respostas_marcadas,
                 }
        if chave:
            registrar_envio(estudante_logado_id, chave, "simulados/salvar", corpo, 201)
        db.session.commit()
        return jsonify(corpo), 201

    except IntegrityError:
        # Outro envio com a mesma chave salvou primeiro (chegaram juntos).
        db.session.rollback()
        repetido = chave and resposta_guardada(estudante_logado_id, chave)
        if repetido:
            return repetido
        current_app.logger.exception("Falha ao salvar o simulado.")
        return jsonify({"erro": "Falha ao salvar o simulado."}), 500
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
        com_origem_inedita(consulta)
        .order_by(
            ResultadoSimulado.data_envio.desc(),
            ResultadoSimulado.id.desc(),
        )
        .offset((pagina - 1) * por_pagina)
        .limit(por_pagina)
        .all()
    )

    historico_serializado = [
        serializar_simulado(*linha) for linha in simulados_estudante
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
        com_origem_inedita(ResultadoSimulado.query.filter_by(estudante_id=estudante_id))
        .order_by(ResultadoSimulado.data_envio.asc(), ResultadoSimulado.id.asc())
        .all()
    )

    por_materia = {}
    evolucao = []
    questoes_resolvidas = 0
    acertos_totais = 0
    for simulado, identificador, modo, origem in simulados:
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
            **origem_inedita(identificador, modo, origem),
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


# Números públicos da página inicial ("X questões resolvidas no site").
# A soma roda no banco (sem carregar as respostas) e fica guardada na memória
# do processo por alguns minutos, então muitos acessos custam uma consulta só.
CACHE_PUBLICO_SEGUNDOS = 600
_cache_publico = {"valor": None, "expira_em": 0.0}


def _numeros_publicos():
    agora = monotonic()
    if _cache_publico["valor"] is not None and agora < _cache_publico["expira_em"]:
        return _cache_publico["valor"]
    simulados, questoes = db.session.query(
        db.func.count(ResultadoSimulado.id),
        db.func.coalesce(db.func.sum(ResultadoSimulado.questoes_totais), 0),
    ).one()
    revisoes = db.session.query(db.func.count(RespostaRevisao.id)).scalar() or 0
    revisoes_ineditas = db.session.query(
        db.func.coalesce(db.func.sum(SessaoInedita.quantidade_respondida), 0),
    ).filter(SessaoInedita.modo == "review").scalar()
    valor = {
        "questions_solved": int(questoes) + int(revisoes) + int(revisoes_ineditas),
        "completed_simulations": int(simulados),
    }
    _cache_publico.update(valor=valor, expira_em=agora + CACHE_PUBLICO_SEGUNDOS)
    return valor


@simulados_bp.route('/api/estatisticas/publicas', methods=['GET'])
@limiter.limit("60 per minute")
def estatisticas_publicas():
    resposta = jsonify(_numeros_publicos())
    resposta.headers["Cache-Control"] = f"public, max-age={CACHE_PUBLICO_SEGUNDOS}"
    return resposta, 200
