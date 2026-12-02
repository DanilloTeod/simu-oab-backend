"""Recorrige os simulados e as revisões já salvos com o gabarito atual.

O servidor grava o acerto de cada questão ("is_correct" e "acertou") e o total
de acertos ("questoes_corretas") no momento em que o aluno envia. Se um
gabarito for corrigido depois, esses valores antigos não mudam sozinhos.
Este script refaz a correção a partir de app/data/gabaritos.json e também
atualiza a matéria gravada em cada resposta.

Primeiro rode sem nada para só ver o que mudaria (não grava):

    python scripts/recorrigir_simulados.py

Se estiver tudo certo, rode de novo gravando:

    python scripts/recorrigir_simulados.py --aplicar
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.extensions import db  # noqa: E402
from app.gabaritos import gabarito_da_edicao, resposta_correta  # noqa: E402
from app.models import RespostaRevisao, ResultadoSimulado  # noqa: E402


def _questao(edicao, question_id):
    gabarito = gabarito_da_edicao(edicao)
    if not gabarito or question_id not in gabarito:
        return None
    return gabarito[question_id]


def _acerto_atual(edicao, question_id, opcao):
    """Acerto pelo gabarito atual, ou None se a questão não existir mais."""
    questao = _questao(edicao, question_id)
    if questao is None or not opcao:
        return None
    return resposta_correta(questao, str(opcao).lower())


def _materia_atual(edicao, question_id):
    questao = _questao(edicao, question_id)
    return questao["materia"] if questao else None


def recorrigir(aplicar=False):
    """Recorrige tudo e devolve um resumo. Só grava com aplicar=True."""
    resumo = {"simulados": 0, "questoes": 0, "alunos": set(), "revisoes": 0, "mudancas": []}

    for simulado in ResultadoSimulado.query.order_by(ResultadoSimulado.id).all():
        respostas = simulado.respostas_marcadas or []
        novas = []
        diferenca = 0
        for resposta in respostas:
            nova = dict(resposta)
            # Simulado de várias edições guarda a edição em cada resposta.
            edicao = resposta.get("edition", simulado.edicao_prova)
            acerto = _acerto_atual(edicao, resposta.get("question_id"), resposta.get("selected_option"))
            if acerto is not None and acerto != bool(resposta.get("is_correct")):
                nova["is_correct"] = acerto
                diferenca += 1 if acerto else -1
                resumo["questoes"] += 1
                resumo["mudancas"].append(
                    f"simulado {simulado.id} (aluno {simulado.estudante_id}): "
                    f"{edicao}º questão {resposta.get('question_id')} "
                    f"marcou {resposta.get('selected_option')} -> {'acerto' if acerto else 'erro'}"
                )
            # Matéria também vem do gabarito (nomes unificados, ex.: "eca").
            materia = _materia_atual(edicao, resposta.get("question_id"))
            if materia and resposta.get("subject") != materia:
                nova["subject"] = materia
            novas.append(nova)
        if novas != respostas:
            resumo["simulados"] += 1
            resumo["alunos"].add(simulado.estudante_id)
            if aplicar:
                # Lista nova (e não a mesma alterada) para o SQLAlchemy
                # perceber a mudança na coluna JSON.
                simulado.respostas_marcadas = novas
                simulado.questoes_corretas = max(0, simulado.questoes_corretas + diferenca)

    for revisao in RespostaRevisao.query.order_by(RespostaRevisao.id).all():
        acerto = _acerto_atual(revisao.edicao_prova, revisao.question_id, revisao.alternativa_marcada)
        materia = _materia_atual(revisao.edicao_prova, revisao.question_id)
        muda_acerto = acerto is not None and acerto != revisao.acertou
        muda_materia = materia is not None and materia != revisao.materia
        if muda_acerto or muda_materia:
            resumo["revisoes"] += 1
            resumo["alunos"].add(revisao.estudante_id)
            if aplicar:
                if muda_acerto:
                    revisao.acertou = acerto
                if muda_materia:
                    revisao.materia = materia

    if aplicar:
        db.session.commit()
    resumo["alunos"] = len(resumo["alunos"])
    return resumo


def main():
    from app import create_app

    aplicar = "--aplicar" in sys.argv[1:]
    with create_app().app_context():
        resumo = recorrigir(aplicar=aplicar)
    for linha in resumo["mudancas"]:
        print(linha)
    print(
        f"{resumo['simulados']} simulado(s) mudando ({resumo['questoes']} questão(ões) com acerto diferente), "
        f"{resumo['revisoes']} resposta(s) do modo revisão, {resumo['alunos']} aluno(s)."
    )
    if aplicar:
        print("Gravado.")
    else:
        print("Nada foi gravado. Para gravar: python scripts/recorrigir_simulados.py --aplicar")


if __name__ == "__main__":
    main()
