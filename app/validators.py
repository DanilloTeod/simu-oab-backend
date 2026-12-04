import re

from app.gabaritos import gabarito_da_edicao, resposta_correta

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_SENHA = 8
MAX_SENHA = 128
MAX_QUESTOES_SIMULADO = 80
MIN_EDICAO = 1
MAX_EDICAO = 200
# Simulado que mistura edições (treino por matéria com várias provas).
EDICAO_VARIAS = 0
OPCOES_VALIDAS = {"a", "b", "c", "d"}

# Senhas muito comuns que passam no tamanho mínimo.
SENHAS_COMUNS = frozenset({
    "12345678", "123456789", "1234567890", "11111111", "00000000",
    "87654321", "qwertyui", "qwerty123", "qwertyuiop", "password",
    "password1", "senha123", "senha1234", "senhasenha", "abc12345",
    "abcd1234", "12341234", "iloveyou", "admin123", "brasil123",
    "mudar123", "estudante", "oab12345", "oab123456",
})


def email_valido(email):
    return (
        isinstance(email, str)
        and 0 < len(email.strip()) <= 150
        and EMAIL_PATTERN.fullmatch(email.strip()) is not None
    )


def erro_de_senha(senha):
    """Retorna a mensagem de erro da senha, ou None se ela é aceitável."""
    if not isinstance(senha, str) or len(senha) < MIN_SENHA:
        return f"A senha deve ter pelo menos {MIN_SENHA} caracteres."
    if len(senha) > MAX_SENHA:
        return f"A senha deve ter no máximo {MAX_SENHA} caracteres."
    if senha.lower() in SENHAS_COMUNS or len(set(senha)) == 1:
        return "Escolha uma senha menos previsível."
    return None


def _inteiro(valor):
    return type(valor) is int


def _edicao_inteira(valor):
    if isinstance(valor, str) and valor.isdigit():
        return int(valor)
    return valor


def validar_simulado(dados):
    """Valida o payload de /api/simulados/salvar e corrige as respostas.

    A correção usa o gabarito do servidor: "score", "is_correct" e "subject"
    enviados pelo cliente são ignorados, para que a nota não possa ser forjada.

    Com "edition" igual a EDICAO_VARIAS (0), o simulado mistura questões de
    várias edições (treino por matéria): cada resposta traz a própria
    "edition", que também é guardada junto da resposta.

    Retorna (campos_normalizados, None) ou (None, mensagem_de_erro).
    """
    if not isinstance(dados, dict):
        return None, "Dados do simulado incompletos."

    obrigatorios = {"edition", "total_questions", "answers"}
    if not obrigatorios.issubset(dados):
        return None, "Dados do simulado incompletos."

    edicao = _edicao_inteira(dados["edition"])
    varias = edicao == EDICAO_VARIAS and _inteiro(edicao)
    if varias:
        gabarito = None
        limite = MAX_QUESTOES_SIMULADO
    else:
        if not _inteiro(edicao) or not MIN_EDICAO <= edicao <= MAX_EDICAO:
            return None, "Edição do exame inválida."
        gabarito = gabarito_da_edicao(edicao)
        if gabarito is None:
            return None, "Edição do exame inválida."
        limite = min(MAX_QUESTOES_SIMULADO, len(gabarito))

    total = dados["total_questions"]
    respostas = dados["answers"]
    if not _inteiro(total) or not 1 <= total <= limite:
        return None, "Quantidade de questões inválida."
    if not isinstance(respostas, list) or len(respostas) > total:
        return None, "Lista de respostas inválida."

    normalizadas = []
    acertos = 0
    vistas = set()
    for resposta in respostas:
        if not isinstance(resposta, dict):
            return None, "Lista de respostas inválida."
        if varias:
            edicao_resposta = _edicao_inteira(resposta.get("edition"))
            if not _inteiro(edicao_resposta) or not MIN_EDICAO <= edicao_resposta <= MAX_EDICAO:
                return None, "Edição do exame inválida."
            gabarito = gabarito_da_edicao(edicao_resposta)
            if gabarito is None:
                return None, "Edição do exame inválida."
        else:
            edicao_resposta = edicao
        question_id = resposta.get("question_id")
        opcao = resposta.get("selected_option")
        if not _inteiro(question_id) or question_id not in gabarito:
            return None, "Identificador de questão inválido."
        if (edicao_resposta, question_id) in vistas:
            return None, "Questão repetida na lista de respostas."
        vistas.add((edicao_resposta, question_id))
        if not isinstance(opcao, str) or opcao.lower() not in OPCOES_VALIDAS:
            return None, "Alternativa marcada inválida."
        questao = gabarito[question_id]
        opcao = opcao.lower()
        correta = resposta_correta(questao, opcao)
        acertos += correta
        normalizada = {
            "question_id": question_id,
            "subject": questao["materia"],
            "selected_option": opcao,
            "is_correct": correta,
        }
        if varias:
            normalizada["edition"] = edicao_resposta
        normalizadas.append(normalizada)

    # Em uma prova completa, sabemos o conjunto de questões, mesmo sem resposta.
    if not varias and total == len(gabarito):
        acertos += sum(
            questao["correta"] is None
            for question_id, questao in gabarito.items()
            if (edicao, question_id) not in vistas
        )

    return {
        "edicao_prova": edicao,
        "questoes_totais": total,
        "questoes_corretas": acertos,
        "respostas_marcadas": normalizadas,
    }, None


def validar_respostas_revisao(dados):
    """Valida e corrige o payload de /api/revisao/salvar.

    Cada resposta traz a própria edição, porque uma sessão de revisão
    mistura questões de exames diferentes. Assim como no simulado, a
    correção e a matéria vêm do gabarito do servidor.
    Retorna (lista_normalizada, None) ou (None, mensagem_de_erro).
    """
    if not isinstance(dados, dict) or not isinstance(dados.get("answers"), list):
        return None, "Lista de respostas inválida."
    respostas = dados["answers"]
    if not 1 <= len(respostas) <= MAX_QUESTOES_SIMULADO:
        return None, "Quantidade de questões inválida."

    normalizadas = []
    vistas = set()
    for resposta in respostas:
        if not isinstance(resposta, dict):
            return None, "Lista de respostas inválida."
        edicao = resposta.get("edition")
        if isinstance(edicao, str) and edicao.isdigit():
            edicao = int(edicao)
        gabarito = gabarito_da_edicao(edicao) if _inteiro(edicao) else None
        if gabarito is None:
            return None, "Edição do exame inválida."
        question_id = resposta.get("question_id")
        if not _inteiro(question_id) or question_id not in gabarito:
            return None, "Identificador de questão inválido."
        if (edicao, question_id) in vistas:
            return None, "Questão repetida na lista de respostas."
        vistas.add((edicao, question_id))
        opcao = resposta.get("selected_option")
        if not isinstance(opcao, str) or opcao.lower() not in OPCOES_VALIDAS:
            return None, "Alternativa marcada inválida."
        questao = gabarito[question_id]
        opcao = opcao.lower()
        normalizadas.append({
            "edition": edicao,
            "question_id": question_id,
            "subject": questao["materia"],
            "selected_option": opcao,
            "is_correct": resposta_correta(questao, opcao),
        })
    return normalizadas, None
