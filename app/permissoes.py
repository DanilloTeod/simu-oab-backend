"""Hierarquia do painel admin: owners, administradores e cargos.

- Owner: acesso a tudo, inclusive à aba Cargos (criar cargos e dar cargos
  às contas). Definido pelos emails de OWNER_EMAILS; sem essa variável, os
  emails de ADMIN_EMAILS fazem esse papel. Se nenhum dos dois existir, todo
  administrador é tratado como owner (o painel continua como era antes).
- Administrador (estudante.is_admin): todas as áreas, menos Cargos.
- Cargo (estudante.cargo_id): só as áreas marcadas no cargo.
"""
import os

from flask import jsonify
from flask_jwt_extended import get_jwt_identity

from app.extensions import db

# Áreas do painel que um cargo pode liberar, na ordem das abas do front.
AREAS = [
    {
        "id": "visao_geral",
        "nome": "Visão geral",
        "descricao": "Resumo do site e quem está online.",
    },
    {
        "id": "alunos",
        "nome": "Alunos",
        "descricao": "Ver alunos, editar dados, temas e apagar histórico.",
    },
    {
        "id": "excluir_contas",
        "nome": "Excluir contas",
        "descricao": "Excluir contas de alunos (precisa também de Alunos).",
    },
    {
        "id": "nova_conta",
        "nome": "Nova conta",
        "descricao": "Criar contas de aluno sem confirmação por email.",
    },
    {
        "id": "excluidas",
        "nome": "Contas excluídas",
        "descricao": "Ver contas excluídas e os simulados mantidos.",
    },
    {
        "id": "apoio",
        "nome": "Apoio (Pix)",
        "descricao": "Configurar o botão Apoie o projeto e a chave Pix.",
    },
    {
        "id": "apoiadores",
        "nome": "Apoiadores",
        "descricao": "Ver avisos de Pix e mandar agradecimentos.",
    },
    {
        "id": "emails",
        "nome": "Emails",
        "descricao": "Modelos de email e escrever emails para os alunos.",
    },,
    {
        "id": "novidades",
        "nome": "Novidades",
        "descricao": "Publicar e editar as novidades do site.",
    },
]
IDS_AREAS = [area["id"] for area in AREAS]


def _lista_de_emails(variavel):
    return {
        item.strip().lower()
        for item in os.getenv(variavel, "").split(",")
        if item.strip()
    }


def emails_owner():
    """Emails dos owners (OWNER_EMAILS, ou ADMIN_EMAILS sem ela)."""
    if os.getenv("OWNER_EMAILS", "").strip():
        return _lista_de_emails("OWNER_EMAILS")
    return _lista_de_emails("ADMIN_EMAILS")


def eh_owner(estudante):
    if estudante is None or estudante.is_deleted:
        return False
    emails = emails_owner()
    if not emails:
        return bool(estudante.is_admin)
    return (estudante.email or "").strip().lower() in emails


def normalizar_areas(valor):
    """Só ids conhecidos, sem repetição e na ordem de AREAS."""
    if not isinstance(valor, (list, tuple)):
        return []
    escolhidas = set(valor)
    return [area for area in IDS_AREAS if area in escolhidas]


def areas_do_estudante(estudante):
    """Áreas do painel que a conta pode abrir (lista vazia = sem acesso)."""
    if estudante is None or estudante.is_deleted:
        return []
    if estudante.is_admin or eh_owner(estudante):
        return list(IDS_AREAS)
    if estudante.cargo is not None:
        return normalizar_areas(estudante.cargo.permissoes)
    return []


def tem_acesso_ao_painel(estudante):
    return bool(areas_do_estudante(estudante)) or eh_owner(estudante)


def pode(estudante, area):
    return area in areas_do_estudante(estudante)


def papel(estudante):
    """Resumo do papel da conta para o painel e para o login."""
    if eh_owner(estudante):
        tipo = "owner"
    elif estudante.is_admin:
        tipo = "admin"
    elif estudante.cargo is not None:
        tipo = "cargo"
    else:
        tipo = "aluno"
    return {
        "tipo": tipo,
        "cargo_id": estudante.cargo_id if tipo == "cargo" else None,
        "cargo_nome": estudante.cargo.nome if tipo == "cargo" else None,
    }


def acesso(estudante):
    """O que o front precisa para montar o painel desta conta."""
    return {
        "owner": eh_owner(estudante),
        "areas": areas_do_estudante(estudante),
    }


def _estudante_atual():
    from app.models import Estudante

    try:
        return db.session.get(Estudante, int(get_jwt_identity()))
    except (TypeError, ValueError):
        return None


def exigir_acesso(area=None):
    """(estudante, None) se pode; senão (None, resposta de erro).

    Sem área, basta ter acesso a alguma parte do painel.
    """
    estudante = _estudante_atual()
    if not estudante:
        return None, (jsonify({"erro": "Estudante não encontrado."}), 404)
    permitido = (
        tem_acesso_ao_painel(estudante) if area is None
        else pode(estudante, area)
    )
    if not permitido:
        mensagem = (
            "Acesso restrito a administradores." if area is None
            else "Seu cargo não dá acesso a esta parte do painel."
        )
        return None, (jsonify({"erro": mensagem}), 403)
    return estudante, None


def exigir_owner():
    estudante = _estudante_atual()
    if not estudante:
        return None, (jsonify({"erro": "Estudante não encontrado."}), 404)
    if not eh_owner(estudante):
        return None, (jsonify({"erro": "Só os owners podem fazer isso."}), 403)
    return estudante, None


def pode_gerenciar_conta(ator, alvo):
    """Contas com acesso ao painel só podem ser mexidas por owners.

    Evita que alguém com o cargo "Alunos" troque a senha de um owner ou de
    outro administrador e assuma a conta.
    """
    if eh_owner(ator):
        return True
    return not tem_acesso_ao_painel(alvo)
