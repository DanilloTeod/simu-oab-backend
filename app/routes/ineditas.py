"""Sessões de inéditas, com correção e revisão restritas ao titular."""
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity, jwt_required
from sqlalchemy import select, update

from app.extensions import db, limiter
from app.models import ResultadoSimulado, SessaoInedita
from app.questoes_autorais import (
    DIFICULDADES,
    CatalogoInvalido,
    carregar_autorais,
    carregar_oficiais_elegiveis,
    descrever_catalogo,
    selecionar_questoes,
)
from app.sessions import coordenar_escrita_do_aluno
from app.validators import EDICAO_VARIAS, MAX_QUESTOES_SIMULADO, OPCOES_VALIDAS

ineditas_bp = Blueprint("ineditas", __name__, url_prefix="/api/ineditas")
RETENCAO_SEM_CORRECAO = timedelta(days=7)


@ineditas_bp.errorhandler(CatalogoInvalido)
def catalogo_indisponivel(erro):
    current_app.logger.error("Falha na modalidade inéditas: %s", type(erro).__name__)
    return jsonify(erro="Catálogo de inéditas temporariamente indisponível."), 503


@ineditas_bp.get("/catalogo")
@limiter.limit("60 per minute")
def catalogo():
    return jsonify(descrever_catalogo(carregar_autorais(), carregar_oficiais_elegiveis()))


def erros_autorais(estudante_id, autorais):
    """Prioriza matéria, número de erros e recência; o último acerto resolve."""
    if not autorais:
        return []

    ultimas = {}
    erradas = Counter()
    por_materia = Counter()
    acertos_por_materia = Counter()
    tentativas = db.session.execute(
        select(SessaoInedita.respostas)
        .where(
            SessaoInedita.estudante_id == estudante_id,
            SessaoInedita.corrigida_em.is_not(None),
        )
        .order_by(SessaoInedita.corrigida_em.asc(), SessaoInedita.id.asc())
    ).scalars()
    for ordem, respostas in enumerate(tentativas):
        for resposta in respostas:
            identificador = resposta["question_id"]
            if identificador not in autorais:
                continue
            materia = autorais[identificador]["pergunta"]["subject"]
            por_materia[materia] += 1
            acertos_por_materia[materia] += resposta["is_correct"]
            erradas[identificador] += not resposta["is_correct"]
            ultimas[identificador] = (resposta["is_correct"], materia, ordem)

    pendentes = [identificador for identificador, ultima in ultimas.items() if not ultima[0]]
    pendentes.sort(key=lambda identificador: (
        acertos_por_materia[ultimas[identificador][1]] / por_materia[ultimas[identificador][1]],
        -erradas[identificador],
        -ultimas[identificador][2],
        identificador,
    ))
    return pendentes


@ineditas_bp.get("/revisao")
@jwt_required()
@limiter.limit("60 per minute")
def pendencias():
    pendentes = erros_autorais(int(get_jwt_identity()), carregar_autorais())
    return jsonify(total_pending=len(pendentes))


def parametros(dados):
    if not isinstance(dados, dict):
        return None, "Informe os parâmetros da sessão."

    modo, origem = dados.get("mode"), dados.get("source")
    materia, dificuldade = dados.get("subject"), dados.get("difficulty")
    materias = dados.get("subjects")
    quantidade = dados.get("quantity")
    if modo not in ("training", "simulation", "review"):
        return None, "Modo de sessão inválido."
    if origem not in ("authorial", "mixed"):
        return None, "Origem das questões inválida."
    if type(quantidade) is not int or not 1 <= quantidade <= MAX_QUESTOES_SIMULADO:
        return None, f"Escolha de 1 a {MAX_QUESTOES_SIMULADO} questões."
    if origem == "mixed" and quantidade < 2:
        return None, "Um simulado ou treino misto precisa de pelo menos duas questões."
    if modo == "training" and (not isinstance(materia, str) or not materia or len(materia) > 80):
        return None, "Escolha uma matéria para o treino."
    if modo != "training" and materia is not None:
        return None, "O filtro de matéria está disponível no treino."
    if materias is not None and (
        modo != "simulation"
        or not isinstance(materias, list)
        or not 1 <= len(materias) <= MAX_QUESTOES_SIMULADO
        or any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in materias)
        or len(set(materias)) != len(materias)
    ):
        return None, "Escolha matérias distintas para o simulado."
    if dificuldade is not None and dificuldade not in DIFICULDADES:
        return None, "Dificuldade inválida."
    if modo == "review" and (origem != "authorial" or dificuldade is not None):
        return None, "A revisão de inéditas usa a fila de erros autorais."
    filtro_materias = frozenset(materias or ([materia] if materia else []))
    return (modo, origem, filtro_materias, dificuldade, quantidade), None


def sessao_do_aluno(identificador, estudante_id):
    return db.session.execute(
        select(SessaoInedita).filter_by(id=identificador, estudante_id=estudante_id)
    ).scalar_one_or_none()


def resultado(sessao):
    marcadas = {}
    for resposta in sessao.respostas:
        identificador = resposta["question_id"]
        if isinstance(identificador, int):
            identificador = f"{resposta['edition']}:{identificador}"
        marcadas[identificador] = resposta["selected_option"]
    return {
        "score": sum(resposta["is_correct"] for resposta in sessao.respostas),
        "total_questions": len(sessao.questoes),
        "answers": marcadas,
        "solutions": {questao["pergunta"]["id"]: questao["solucao"] for questao in sessao.questoes},
    }


def serializar(sessao):
    corpo = {
        "id": sessao.id,
        "mode": sessao.modo,
        "questions": [questao["pergunta"] for questao in sessao.questoes],
    }
    if sessao.corrigida_em is not None:
        corpo["result"] = resultado(sessao)
    return corpo


@ineditas_bp.post("/sessoes")
@jwt_required()
@limiter.limit("30 per hour")
def criar_sessao():
    valores, erro = parametros(request.get_json(silent=True))
    if erro:
        return jsonify(erro=erro), 400

    estudante_id = int(get_jwt_identity())
    modo, origem, materias, dificuldade, quantidade = valores
    autorais = carregar_autorais()
    if modo == "review":
        pendentes = erros_autorais(estudante_id, autorais)
        disponiveis = len(pendentes)
        selecionadas = [autorais[identificador] for identificador in pendentes[:quantidade]]
    else:
        oficiais = carregar_oficiais_elegiveis() if origem == "mixed" else []
        selecionadas, disponiveis = selecionar_questoes(
            autorais, oficiais, modo, origem, materias, dificuldade, quantidade,
        )

    if len(selecionadas) != quantidade:
        return jsonify(erro="A quantidade solicitada supera a disponibilidade.", available=disponiveis), 409

    if not coordenar_escrita_do_aluno(estudante_id, int(get_jwt()["auth_version"])):
        return jsonify(erro="A sessão da conta foi encerrada."), 401

    agora = datetime.now(UTC)
    db.session.query(SessaoInedita).filter(
        SessaoInedita.estudante_id == estudante_id,
        SessaoInedita.corrigida_em.is_(None),
        SessaoInedita.criada_em < agora - RETENCAO_SEM_CORRECAO,
    ).delete(synchronize_session=False)
    sessao = SessaoInedita(
        id=uuid4().hex, estudante_id=estudante_id, modo=modo, origem=origem,
        questoes=selecionadas, criada_em=agora,
    )
    db.session.add(sessao)
    db.session.commit()
    return jsonify(serializar(sessao)), 201


@ineditas_bp.get("/sessoes/<identificador>")
@jwt_required()
def obter_sessao(identificador):
    sessao = sessao_do_aluno(identificador, int(get_jwt_identity()))
    if sessao is None:
        return jsonify(erro="Sessão não encontrada."), 404
    return jsonify(serializar(sessao))


@ineditas_bp.post("/sessoes/<identificador>/corrigir")
@jwt_required()
@limiter.limit("60 per hour")
def corrigir(identificador):
    estudante_id = int(get_jwt_identity())
    sessao = sessao_do_aluno(identificador, estudante_id)
    if sessao is None:
        return jsonify(erro="Sessão não encontrada."), 404
    if sessao.corrigida_em is not None:
        return jsonify(resultado(sessao))

    dados = request.get_json(silent=True)
    marcadas = dados.get("answers") if isinstance(dados, dict) else None
    questoes = {questao["pergunta"]["id"]: questao for questao in sessao.questoes}
    if not isinstance(marcadas, dict) or any(
        identificador not in questoes or not isinstance(opcao, str) or opcao not in OPCOES_VALIDAS
        for identificador, opcao in marcadas.items()
    ):
        return jsonify(erro="As respostas devem pertencer à sessão e usar alternativas de A a D."), 400

    respostas = []
    for questao_id, questao in questoes.items():
        if questao_id not in marcadas:
            continue
        pergunta, solucao = questao["pergunta"], questao["solucao"]
        opcao = marcadas[questao_id]
        respostas.append({
            "question_id": pergunta.get("question_id", questao_id),
            "edition": pergunta.get("edition", EDICAO_VARIAS),
            "subject": pergunta["subject"],
            "selected_option": opcao,
            "is_correct": opcao == solucao["correta"],
        })

    if not coordenar_escrita_do_aluno(estudante_id, int(get_jwt()["auth_version"])):
        return jsonify(erro="A sessão da conta foi encerrada."), 401

    agora = datetime.now(UTC)
    assumida = db.session.execute(
        update(SessaoInedita)
        .where(
            SessaoInedita.id == sessao.id,
            SessaoInedita.estudante_id == estudante_id,
            SessaoInedita.corrigida_em.is_(None),
        )
        .values(respostas=respostas, corrigida_em=agora, quantidade_respondida=len(respostas))
        .execution_options(synchronize_session=False)
    ).rowcount
    if not assumida:
        db.session.rollback()
        sessao = sessao_do_aluno(identificador, estudante_id)
        if sessao is None:
            return jsonify(erro="Sessão não encontrada."), 404
        return jsonify(resultado(sessao))

    if sessao.modo != "review":
        registro = ResultadoSimulado(
            estudante_id=estudante_id,
            edicao_prova=EDICAO_VARIAS,
            questoes_totais=len(questoes),
            questoes_corretas=sum(resposta["is_correct"] for resposta in respostas),
            respostas_marcadas=respostas,
            data_envio=agora,
        )
        db.session.add(registro)
        db.session.flush()
        sessao.resultado_id = registro.id

    db.session.commit()
    return jsonify(resultado(sessao))
