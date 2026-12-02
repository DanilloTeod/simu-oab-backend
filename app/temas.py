"""Temas de cor que dependem de liberação por conta.

Os temas básicos (papel, papel escuro, oceano, oceano noturno, pôr do sol e
pôr do sol noturno) ficam disponíveis para todos e não passam pelo servidor.
Os temas abaixo (e as cores exclusivas do cartão de resultado) só aparecem
para quem recebeu a liberação no painel admin.
Administradores veem todos.
"""

from flask import current_app

TEMAS_EXTRAS = (
    "mist",
    "mist-dark",
    "forest",
    "forest-dark",
    "plum",
    "personal",
    # Cores exclusivas do cartão de resultado compartilhável.
    "card-purple-black",
    "card-white-gray",
)


def normalizar_temas(valor):
    """Devolve só os ids conhecidos, sem repetição e na ordem de TEMAS_EXTRAS."""
    if not isinstance(valor, (list, tuple)):
        return []
    escolhidos = set(valor)
    return [tema for tema in TEMAS_EXTRAS if tema in escolhidos]


def temas_extras_do_estudante(estudante):
    """Temas extras que a conta pode usar (o que vai para o front)."""
    if estudante.is_admin:
        return list(TEMAS_EXTRAS)

    temas = set(normalizar_temas(estudante.temas_extras))
    if estudante.id in current_app.config["PERSONAL_THEME_STUDENT_IDS"]:
        temas.add("personal")
    return [tema for tema in TEMAS_EXTRAS if tema in temas]
