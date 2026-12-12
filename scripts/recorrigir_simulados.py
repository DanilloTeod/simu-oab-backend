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
import os
import sys
from pathlib import Path

from sqlalchemy import inspect, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.extensions import db  # noqa: E402
from app.gabaritos import gabarito_da_edicao, resposta_correta  # noqa: E402
from app.models import RespostaRevisao, ResultadoSimulado, SessaoInedita  # noqa: E402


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

    simulados_oficiais = ResultadoSimulado.query
    # As sessões da R13 preservam o gabarito usado na correção, inclusive para
    # oficiais de um simulado misto. Bancos antigos ainda não têm o vínculo.
    if inspect(db.session.connection()).has_table(SessaoInedita.__tablename__):
        vinculo_inedito = select(SessaoInedita.id).where(
            SessaoInedita.resultado_id == ResultadoSimulado.id,
        ).exists()
        simulados_oficiais = simulados_oficiais.filter(~vinculo_inedito)
    for simulado in simulados_oficiais.order_by(ResultadoSimulado.id).all():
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


PASTA_BACKEND = Path(__file__).resolve().parent.parent
BANCO_PADRAO = PASTA_BACKEND / "instance" / "banco_dados.db"


def _endereco_do_banco():
    """Usa DATABASE_URL se existir; senão, o banco padrão em instance/.

    O script não usa create_app() porque ele exige JWT_SECRET_KEY e as outras
    variáveis que, no PythonAnywhere, só existem no arquivo WSGI. Para
    recorrigir, basta o banco.
    """
    from dotenv import load_dotenv

    load_dotenv(PASTA_BACKEND / ".env")
    endereco = os.getenv("DATABASE_URL") or f"sqlite:///{BANCO_PADRAO}"
    if endereco.startswith("sqlite:///"):
        arquivo = Path(endereco[len("sqlite:///"):])
        if not arquivo.is_file():
            sys.exit(
                f"Banco não encontrado em {arquivo}. Rode com\n"
                "  DATABASE_URL=sqlite:////caminho/do/banco.db python scripts/recorrigir_simulados.py\n"
                "usando o mesmo DATABASE_URL do arquivo WSGI."
            )
    return endereco


def main():
    from flask import Flask

    aplicar = "--aplicar" in sys.argv[1:]
    app = Flask("recorrigir_simulados")
    app.config["SQLALCHEMY_DATABASE_URI"] = _endereco_do_banco()
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)
    with app.app_context():
        print(f"Banco: {app.config['SQLALCHEMY_DATABASE_URI']}")
        print(f"Simulados salvos no banco: {ResultadoSimulado.query.count()}")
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
