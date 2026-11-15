import re

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_SENHA = 8
MAX_SENHA = 128
MAX_QUESTOES_SIMULADO = 80
MIN_EDICAO = 1
MAX_EDICAO = 200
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


def validar_simulado(dados):
    """Valida o payload de /api/simulados/salvar.

    Retorna (campos_normalizados, None) ou (None, mensagem_de_erro).
    """
    if not isinstance(dados, dict):
        return None, "Dados do simulado incompletos."

    obrigatorios = {"edition", "total_questions", "score", "answers"}
    if not obrigatorios.issubset(dados):
        return None, "Dados do simulado incompletos."

    edicao = dados["edition"]
    if isinstance(edicao, str) and edicao.isdigit():
        edicao = int(edicao)
    if not _inteiro(edicao) or not MIN_EDICAO <= edicao <= MAX_EDICAO:
        return None, "Edição do exame inválida."

    total = dados["total_questions"]
    pontuacao = dados["score"]
    respostas = dados["answers"]
    if not _inteiro(total) or not 1 <= total <= MAX_QUESTOES_SIMULADO:
        return None, "Quantidade de questões inválida."
    if not _inteiro(pontuacao) or not 0 <= pontuacao <= total:
        return None, "Pontuação inválida."
    if not isinstance(respostas, list) or len(respostas) > total:
        return None, "Lista de respostas inválida."

    normalizadas = []
    acertos = 0
    for resposta in respostas:
        if not isinstance(resposta, dict):
            return None, "Lista de respostas inválida."
        question_id = resposta.get("question_id")
        materia = resposta.get("subject")
        opcao = resposta.get("selected_option")
        correta = resposta.get("is_correct")
        if not _inteiro(question_id) or not 0 < question_id <= 100_000:
            return None, "Identificador de questão inválido."
        if not isinstance(materia, str) or not 0 < len(materia) <= 80:
            return None, "Matéria da questão inválida."
        if not isinstance(opcao, str) or opcao.lower() not in OPCOES_VALIDAS:
            return None, "Alternativa marcada inválida."
        if not isinstance(correta, bool):
            return None, "Resultado da questão inválido."
        acertos += correta
        normalizadas.append({
            "question_id": question_id,
            "subject": materia,
            "selected_option": opcao.lower(),
            "is_correct": correta,
        })

    if acertos != pontuacao:
        return None, "A pontuação não confere com as respostas enviadas."

    return {
        "edicao_prova": edicao,
        "questoes_totais": total,
        "questoes_corretas": pontuacao,
        "respostas_marcadas": normalizadas,
    }, None
