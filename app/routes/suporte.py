"""Suporte: o aluno escreve uma mensagem e a API manda por email ao suporte.

Dois usos no site:
- "Reportar erro" durante a prova: vem com a questão atual (edição, número,
  enunciado, alternativas e a alternativa marcada).
- "Falar com o suporte" na página inicial: só a mensagem.

Os dados da conta (id, nome, email...) saem do banco, nunca do corpo da
requisição, e a data/hora é a do servidor. Visitantes podem enviar; nesse caso
o email de contato é opcional e vira o Reply-To.
"""
import logging
import os
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from flask_limiter.util import get_remote_address

from app.date_utils import isoformat_utc
from app import emails
from app.email import email_configurado, enviar
from app.extensions import db, limiter
from app.gabaritos import gabarito_da_edicao
from app.models import Estudante, ResultadoSimulado
from app.validators import OPCOES_VALIDAS, email_valido

suporte_bp = Blueprint("suporte", __name__)
logger = logging.getLogger(__name__)

TIPOS = {"questao", "suporte"}
MIN_MENSAGEM = 5
MAX_MENSAGEM = 2000
MAX_ENUNCIADO = 8000
MAX_ALTERNATIVA = 2000
MAX_CURTO = 200
# Brasil sem horário de verão desde 2019: UTC-3 fixo.
HORARIO_BRASILIA = timezone(timedelta(hours=-3), "BRT")


def _texto(valor, maximo):
    """Texto limpo e cortado no tamanho máximo; None se vazio ou não texto."""
    if not isinstance(valor, str):
        return None
    valor = valor.strip()
    return valor[:maximo] if valor else None


def _destinatario_suporte():
    configurado = os.getenv("SUPPORT_EMAIL", "").strip()
    if configurado:
        return configurado
    return parseaddr(os.getenv("MAIL_FROM", ""))[1] or None


def _estudante_logado():
    """Conta do token, se houver um token válido; senão None (visitante).

    Token vencido ou inválido não bloqueia o envio: a mensagem segue como
    visitante, porque relatar um problema não deve depender da sessão.
    """
    try:
        verify_jwt_in_request(optional=True)
        identidade = get_jwt_identity()
    except Exception:  # noqa: BLE001 - qualquer falha de token = visitante
        return None
    if identidade is None:
        return None
    try:
        estudante = db.session.get(Estudante, int(identidade))
    except (TypeError, ValueError):
        return None
    if estudante is None or estudante.is_deleted:
        return None
    return estudante


def _validar_questao(dados):
    """Valida a questão enviada; devolve (questão, erro)."""
    if not isinstance(dados, dict):
        return None, "Informe a questão que tem o erro."
    edicao = dados.get("edicao")
    numero = dados.get("numero")
    if type(edicao) is not int or type(numero) is not int:
        return None, "Informe a edição e o número da questão."
    gabarito = gabarito_da_edicao(edicao)
    if gabarito is None or numero not in gabarito:
        return None, "Questão não encontrada."

    alternativas = dados.get("alternativas")
    textos = {}
    if isinstance(alternativas, dict):
        for opcao in sorted(OPCOES_VALIDAS):
            texto = _texto(alternativas.get(opcao), MAX_ALTERNATIVA)
            if texto:
                textos[opcao] = texto

    marcada = dados.get("alternativa_marcada")
    posicao = dados.get("posicao")
    total = dados.get("total")
    return {
        "edicao": edicao,
        "numero": numero,
        "materia": gabarito[numero]["materia"],
        "correta": gabarito[numero]["correta"],
        "enunciado": _texto(dados.get("enunciado"), MAX_ENUNCIADO),
        "alternativas": textos,
        "marcada": marcada if marcada in OPCOES_VALIDAS else None,
        "revelada": dados.get("resposta_revelada") is True,
        "posicao": posicao if type(posicao) is int and posicao > 0 else None,
        "total": total if type(total) is int and total > 0 else None,
        "modo": _texto(dados.get("modo"), 40),
    }, None


def _campos_do_usuario(estudante, email_contato):
    """Pares (campo, valor) de quem enviou."""
    if estudante is None:
        return [
            ("Usuário", "visitante (sem conta conectada)"),
            ("Email de contato", email_contato or "não informado"),
        ]
    simulados = ResultadoSimulado.query.filter_by(estudante_id=estudante.id).count()
    return [
        ("Usuário", estudante.nome),
        ("ID da conta", estudante.id),
        ("Email da conta", estudante.email),
        ("Login com Google", "sim" if estudante.google_sub else "não"),
        ("Administrador", "sim" if estudante.is_admin else "não"),
        ("Simulados salvos", simulados),
        ("Última atividade", isoformat_utc(estudante.last_activity_at) or "-"),
    ]


def _campos_da_questao(questao):
    posicao = ""
    if questao["posicao"]:
        posicao = f" (questão {questao['posicao']}"
        posicao += f" de {questao['total']})" if questao["total"] else ")"
    return [
        ("Edição", f"{questao['edicao']}º Exame"),
        ("Número na prova oficial", f"{questao['numero']}{posicao}"),
        ("Matéria", questao["materia"]),
        ("Modo do simulado", questao["modo"] or "-"),
        ("Alternativa marcada pelo aluno", (questao["marcada"] or "nenhuma").upper()),
        ("Gabarito no servidor", (questao["correta"] or "anulada").upper()),
        ("Aluno já tinha visto a resposta", "sim" if questao["revelada"] else "não"),
    ]


def _linhas(campos):
    return [f"{campo}: {valor}" for campo, valor in campos]


def _linhas_da_questao(questao):
    linhas = ["", "--- Questão ---", *_linhas(_campos_da_questao(questao))]
    if questao["enunciado"]:
        linhas += ["", "Enunciado:", questao["enunciado"]]
    for opcao, texto in questao["alternativas"].items():
        linhas.append(f"{opcao.upper()}) {texto}")
    return linhas


@suporte_bp.route("/api/suporte", methods=["POST"])
@limiter.limit("5 per 10 minutes")
@limiter.limit("20 per day")
# Teto para o site todo: protege a caixa de email (e a cota do Gmail).
@limiter.limit("200 per day", key_func=lambda: "suporte-global")
def enviar_mensagem_suporte():
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({"erro": "Envie os dados em JSON."}), 400

    tipo = dados.get("tipo")
    if tipo not in TIPOS:
        return jsonify({"erro": "Tipo de mensagem inválido."}), 400

    mensagem = _texto(dados.get("mensagem"), MAX_MENSAGEM + 1)
    if not mensagem or len(mensagem) < MIN_MENSAGEM:
        return jsonify({"erro": "Escreva uma mensagem com pelo menos 5 caracteres."}), 400
    if len(mensagem) > MAX_MENSAGEM:
        return jsonify({"erro": f"A mensagem pode ter no máximo {MAX_MENSAGEM} caracteres."}), 400

    estudante = _estudante_logado()
    email_contato = None
    if estudante is None:
        bruto = dados.get("email_contato")
        if isinstance(bruto, str) and bruto.strip():
            if not email_valido(bruto):
                return jsonify({"erro": "Informe um email de contato válido."}), 400
            email_contato = bruto.strip().lower()

    questao = None
    if tipo == "questao":
        questao, erro = _validar_questao(dados.get("questao"))
        if erro:
            return jsonify({"erro": erro}), 400

    destinatario = _destinatario_suporte()
    if not destinatario or not email_configurado():
        logger.error("Suporte sem email configurado; defina MAIL_FROM/SUPPORT_EMAIL.")
        return jsonify({"erro": "O suporte está indisponível agora. Tente mais tarde."}), 503

    agora = datetime.now(timezone.utc)
    if questao:
        assunto = (
            f"[Simu OAB] Erro na questão {questao['numero']} "
            f"do {questao['edicao']}º Exame"
        )
    else:
        assunto = "[Simu OAB] Mensagem de suporte"
    assunto += " (visitante)" if estudante is None else f" (conta {estudante.id})"

    remetente = _campos_do_usuario(estudante, email_contato)
    envio = [
        ("Data e hora", f"{agora.astimezone(HORARIO_BRASILIA):%d/%m/%Y %H:%M:%S} (Brasília)"),
        ("UTC", isoformat_utc(agora)),
        ("Página", _texto(dados.get("pagina"), MAX_CURTO) or "-"),
        ("Navegador", _texto(request.headers.get("User-Agent"), 300) or "-"),
        ("IP", get_remote_address() or "-"),
    ]
    linhas = [
        "Mensagem:",
        mensagem,
        "",
        "--- Enviado por ---",
        *_linhas(remetente),
        "",
        *_linhas(envio),
    ]
    dados_questao = None
    if questao:
        linhas += _linhas_da_questao(questao)
        dados_questao = {
            "campos": _campos_da_questao(questao),
            "enunciado": questao["enunciado"],
            "alternativas": list(questao["alternativas"].items()),
        }

    responder_para = estudante.email if estudante else email_contato
    try:
        enviar(
            destinatario,
            emails.mensagem_ao_suporte(
                assunto, "\n".join(linhas), mensagem, remetente, envio, dados_questao,
            ),
            reply_to=responder_para,
        )
    except (OSError, RuntimeError):
        logger.exception("Falha ao enviar mensagem de suporte.")
        return jsonify({
            "erro": "Não foi possível enviar sua mensagem agora. Tente de novo em instantes."
        }), 503

    return jsonify({"mensagem": "Mensagem enviada. Obrigado por avisar!"}), 200
