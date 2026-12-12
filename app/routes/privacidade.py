"""Direitos do titular (LGPD, art. 18) que o próprio aluno exerce pelo site.

- GET /api/perfil/dados: baixa uma cópia de tudo o que o servidor guarda
  sobre a conta (acesso e portabilidade).
- DELETE /api/perfil: exclui a conta e apaga simulados, respostas e avisos
  de apoio via Pix vinculados à conta (eliminação). Pede a senha atual.
"""
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from app.date_utils import isoformat_utc
from app.extensions import db, limiter
from app.models import Apoiador, Estudante, RespostaRevisao, ResultadoSimulado, SessaoInedita
from app.permissoes import tem_acesso_ao_painel
from app.routes.admin import conta_protegida, excluir_conta


privacidade_bp = Blueprint("privacidade", __name__)


def _estudante_logado():
    try:
        estudante = db.session.get(Estudante, int(get_jwt_identity()))
    except (TypeError, ValueError):
        return None
    if not estudante or estudante.is_deleted:
        return None
    return estudante


@privacidade_bp.route("/api/perfil/dados", methods=["GET"])
@jwt_required()
@limiter.limit("10 per hour")
def exportar_dados():
    estudante = _estudante_logado()
    if not estudante:
        return jsonify({"erro": "Estudante não encontrado."}), 404

    simulados = (
        ResultadoSimulado.query.filter_by(estudante_id=estudante.id)
        .order_by(ResultadoSimulado.data_envio.asc(), ResultadoSimulado.id.asc())
        .all()
    )
    revisoes = (
        RespostaRevisao.query.filter_by(estudante_id=estudante.id)
        .order_by(RespostaRevisao.data_envio.asc(), RespostaRevisao.id.asc())
        .all()
    )

    ineditas = (
        SessaoInedita.query.filter_by(estudante_id=estudante.id)
        .order_by(SessaoInedita.criada_em.asc(), SessaoInedita.id.asc())
        .all()
    )
    apoios = (
        Apoiador.query.filter_by(estudante_id=estudante.id)
        .order_by(Apoiador.criado_em.asc())
        .all()
    )

    resposta = jsonify({
        "gerado_em": isoformat_utc(datetime.now(timezone.utc)),
        "conta": {
            "id": estudante.id,
            "nome": estudante.nome,
            "email": estudante.email,
            "administrador": tem_acesso_ao_painel(estudante),
            "login_google_vinculado": bool(estudante.google_sub),
            "temas_extras": estudante.temas_extras or [],
            "receber_avisos_por_email": estudante.aceita_avisos,
            "ultima_atividade": isoformat_utc(estudante.last_activity_at),
            "senha": "Guardada apenas como hash; nem o site consegue lê-la.",
        },
        "simulados": [
            {
                "id": simulado.id,
                "data": isoformat_utc(simulado.data_envio),
                "edicao": simulado.edicao_prova,
                "questoes_totais": simulado.questoes_totais,
                "questoes_corretas": simulado.questoes_corretas,
                "respostas": simulado.respostas_marcadas,
            }
            for simulado in simulados
        ],
        "revisao_de_erros": [
            {
                "data": isoformat_utc(revisao.data_envio),
                "edicao": revisao.edicao_prova,
                "questao": revisao.question_id,
                "materia": revisao.materia,
                "alternativa_marcada": revisao.alternativa_marcada,
                "acertou": revisao.acertou,
            }
            for revisao in revisoes
        ],
        "sessoes_ineditas": [
            {
                "id": sessao.id,
                "modo": sessao.modo,
                "origem": sessao.origem,
                "criada_em": isoformat_utc(sessao.criada_em),
                "corrigida_em": isoformat_utc(sessao.corrigida_em),
                "resultado_id": sessao.resultado_id,
                "questoes": [questao["pergunta"]["id"] for questao in sessao.questoes],
                "respostas": sessao.respostas,
            }
            for sessao in ineditas
        ],
        "apoios_via_pix_informados": [
            {
                "nome": apoio.nome,
                "email": apoio.email,
                "valor_informado": apoio.valor,
                "mensagem": apoio.mensagem,
                "informado_em": isoformat_utc(apoio.criado_em),
                "agradecimento_enviado_em": isoformat_utc(apoio.agradecido_em),
            }
            for apoio in apoios
        ],
    })
    resposta.headers["Cache-Control"] = "no-store"
    resposta.headers["Content-Disposition"] = (
        'attachment; filename="meus-dados-simu-oab.json"'
    )
    return resposta, 200


@privacidade_bp.route("/api/perfil", methods=["DELETE"])
@jwt_required()
@limiter.limit("10 per hour")
def excluir_propria_conta():
    estudante = _estudante_logado()
    if not estudante:
        return jsonify({"erro": "Estudante não encontrado."}), 404

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        dados = {}
    senha = dados.get("senha_atual")
    if not isinstance(senha, str) or not senha:
        return jsonify({"erro": "Informe sua senha atual para excluir a conta."}), 400
    if len(senha) > 128 or not estudante.verificar_senha(senha):
        return jsonify({"erro": "Senha atual incorreta."}), 401

    motivo = conta_protegida(estudante)
    if motivo:
        return jsonify({"erro": motivo}), 409

    excluir_conta(estudante, apagar_simulados=True)
    db.session.commit()
    return jsonify({
        "mensagem": "Conta excluída. Seus dados foram apagados."
    }), 200
