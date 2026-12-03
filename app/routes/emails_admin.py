"""Painel admin → Emails: ver cada modelo de email e mandar um teste para si.

Os exemplos usam dados fictícios; nada é gravado no banco. O teste vai
para o email que o admin escolher (padrão: o da conta dele).
"""
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app import emails
from app.email import email_configurado, enviar
from app.email_layout import html_com_imagens_embutidas, url_do_site
from app.extensions import limiter
from app.routes.admin import exigir_admin
from app.validators import email_valido

BRASILIA = timezone(timedelta(hours=-3))

emails_admin_bp = Blueprint("emails_admin", __name__)
logger = logging.getLogger(__name__)


def _site(caminho=""):
    return (url_do_site() or "https://simu-oab.vercel.app") + caminho


def _codigo(admin):
    return emails.codigo_de_cadastro(admin.nome, "482915", 15, admin.email)


def _senha(admin):
    return emails.redefinicao_de_senha(_site("/?reset_token=exemplo-de-token"))


def _suporte(admin):
    remetente = [
        ("Usuário", "Ana Souza (exemplo)"),
        ("ID da conta", 12),
        ("Email da conta", "ana@example.com"),
    ]
    envio = [
        ("Data e hora", f"{datetime.now(timezone.utc):%d/%m/%Y %H:%M} (UTC)"),
        ("Página", "/simulado"),
    ]
    questao = {
        "campos": [
            ("Edição", "40º Exame"),
            ("Número na prova oficial", "5 (questão 3 de 10)"),
            ("Matéria", "Ética"),
            ("Alternativa marcada pelo aluno", "C"),
            ("Gabarito no servidor", "B"),
        ],
        "enunciado": "Enunciado da questão de exemplo.",
        "alternativas": [("a", "Opção A"), ("b", "Opção B"), ("c", "Opção C"), ("d", "Opção D")],
    }
    mensagem = "Acho que o gabarito desta questão está errado: a correta é a C."
    texto = "Mensagem:\n" + mensagem + "\n\n(exemplo de email do suporte)"
    return emails.mensagem_ao_suporte(
        "[Simu OAB] Erro na questão 5 do 40º Exame (conta 12)",
        texto, mensagem, remetente, envio, questao,
    )


def _pix(admin):
    mudancas = [
        ("ativo", False, True),
        ("chave", "", "exemplo@example.com"),
        ("nome_recebedor", "", "Fulano de Tal"),
    ]
    texto = "\n".join(f"{c}: {a!r} -> {d!r}" for c, a, d in mudancas)
    return emails.chave_pix_alterada(admin, mudancas, texto)


def _apoio(admin):
    apoiador = SimpleNamespace(
        nome="Maria Silva", email="maria@example.com", valor=10.5,
        estudante_id=None, mensagem="Passei na 1ª fase estudando aqui. Obrigada!",
    )
    return emails.apoio_informado(apoiador, _site("/admin?aba=apoiadores"))


def _agradecimento(admin):
    return emails.agradecimento(admin.nome)


# id -> (nome, quem recebe, função que monta o exemplo)
MODELOS = {
    "agradecimento": ("Agradecimento ao apoiador", "Quem fez um Pix, quando você clica em Enviar agradecimento.", _agradecimento),
    "codigo-cadastro": ("Código de cadastro", "Quem está criando uma conta.", _codigo),
    "redefinir-senha": ("Redefinição de senha", 'Quem clicou em "Esqueci minha senha".', _senha),
    "suporte": ("Mensagem ao suporte", 'O suporte, quando alguém usa "Falar com o suporte" ou "Reportar erro".', _suporte),
    "novo-apoio": ("Novo apoio informado", 'O suporte, quando alguém clica em "Já fiz meu Pix".', _apoio),
    "chave-pix": ("Chave Pix alterada", "O suporte, quando a configuração do Pix muda (aviso de segurança).", _pix),
}


def _modelo(modelo_id):
    return MODELOS.get(modelo_id)


@emails_admin_bp.route("/api/admin/emails", methods=["GET"])
@jwt_required()
def listar_modelos():
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    return jsonify({
        "modelos": [
            {"id": modelo_id, "nome": nome, "destinatario": quem, "assunto": montar(admin).assunto}
            for modelo_id, (nome, quem, montar) in MODELOS.items()
        ],
        "email_configurado": email_configurado(),
        "seu_email": admin.email,
    })


@emails_admin_bp.route("/api/admin/emails/<modelo_id>/previa", methods=["GET"])
@jwt_required()
def previa_do_modelo(modelo_id):
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    modelo = _modelo(modelo_id)
    if modelo is None:
        return jsonify({"erro": "Modelo de email não encontrado."}), 404
    email = modelo[2](admin)
    resposta = jsonify({
        "assunto": email.assunto,
        "html": html_com_imagens_embutidas(email),
        "texto": email.texto,
    })
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@emails_admin_bp.route("/api/admin/emails/<modelo_id>/teste", methods=["POST"])
@limiter.limit("10 per minute")
@limiter.limit("50 per day")
@jwt_required()
def enviar_teste(modelo_id):
    admin, erro = exigir_admin("emails")
    if erro:
        return erro
    modelo = _modelo(modelo_id)
    if modelo is None:
        return jsonify({"erro": "Modelo de email não encontrado."}), 404
    dados = request.get_json(silent=True)
    para = dados.get("para") if isinstance(dados, dict) else None
    if para is None or (isinstance(para, str) and not para.strip()):
        para = admin.email
    elif not email_valido(para):
        return jsonify({"erro": "Informe um email válido para receber o teste."}), 400
    para = para.strip()
    if not email_configurado():
        return jsonify({"erro": "O envio de emails não está configurado no servidor."}), 503
    email = modelo[2](admin)
    # Hora no fim do assunto: o Gmail junta numa conversa só emails com o
    # mesmo assunto, e o teste se misturaria com o email de verdade.
    hora = datetime.now(timezone.utc).astimezone(BRASILIA).strftime("%H:%M:%S")
    email.assunto = f"[Teste] {email.assunto} · {hora}"
    try:
        enviar(para, email)
    except (OSError, RuntimeError):
        logger.exception("Falha ao enviar o email de teste %s.", modelo_id)
        return jsonify({"erro": "Não foi possível enviar o email agora. Tente de novo."}), 503
    return jsonify({"mensagem": f"Email de teste enviado para {para}."}), 200
