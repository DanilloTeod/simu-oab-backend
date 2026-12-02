"""Testes do script que recorrige simulados já salvos (scripts/recorrigir_simulados.py)."""
import importlib.util
from pathlib import Path

from app.extensions import db
from app.models import RespostaRevisao, ResultadoSimulado
from test_ import app  # noqa: F401 (fixture)

_spec = importlib.util.spec_from_file_location(
    "recorrigir_simulados", Path(__file__).parent / "scripts" / "recorrigir_simulados.py"
)
recorrigir_simulados = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recorrigir_simulados)


def _dados(app):
    with app.app_context():
        aluno = app.config["TEST_STUDENT_ID"]
        # 41º questão 37: gabarito oficial D (antes estava C).
        simulado = ResultadoSimulado(
            estudante_id=aluno, edicao_prova=41, questoes_totais=2, questoes_corretas=1,
            respostas_marcadas=[
                {"question_id": 37, "subject": "civil", "selected_option": "d", "is_correct": False},
                {"question_id": 38, "subject": "civil", "selected_option": "b", "is_correct": True},
            ],
        )
        varias = ResultadoSimulado(
            estudante_id=aluno, edicao_prova=0, questoes_totais=1, questoes_corretas=1,
            respostas_marcadas=[
                {"edition": 41, "question_id": 37, "subject": "civil", "selected_option": "c", "is_correct": True},
            ],
        )
        revisao = RespostaRevisao(
            estudante_id=aluno, edicao_prova=41, question_id=37, materia="civil",
            alternativa_marcada="d", acertou=False,
        )
        # Matéria com nome antigo: 41º questão 43 agora é "eca".
        materia_antiga = ResultadoSimulado(
            estudante_id=aluno, edicao_prova=41, questoes_totais=1, questoes_corretas=0,
            respostas_marcadas=[
                {"question_id": 43, "subject": "estatutodacriancaedoadolescente",
                 "selected_option": "b", "is_correct": False},
            ],
        )
        db.session.add_all([simulado, varias, revisao, materia_antiga])
        db.session.commit()
        return simulado.id, varias.id, revisao.id, materia_antiga.id


def test_sem_aplicar_so_mostra(app):
    ids = _dados(app)
    with app.app_context():
        resumo = recorrigir_simulados.recorrigir(aplicar=False)
        assert resumo["simulados"] == 3
        assert resumo["questoes"] == 2
        assert resumo["revisoes"] == 1
        assert resumo["alunos"] == 1
        assert db.session.get(ResultadoSimulado, ids[0]).questoes_corretas == 1
        assert db.session.get(RespostaRevisao, ids[2]).acertou is False


def test_aplicar_recorrige_nota_respostas_e_revisao(app):
    ids = _dados(app)
    with app.app_context():
        recorrigir_simulados.recorrigir(aplicar=True)
    with app.app_context():
        simulado = db.session.get(ResultadoSimulado, ids[0])
        assert simulado.questoes_corretas == 2
        assert simulado.respostas_marcadas[0]["is_correct"] is True
        assert simulado.respostas_marcadas[1]["is_correct"] is True
        varias = db.session.get(ResultadoSimulado, ids[1])
        assert varias.questoes_corretas == 0
        assert varias.respostas_marcadas[0]["is_correct"] is False
        assert db.session.get(RespostaRevisao, ids[2]).acertou is True
        assert db.session.get(ResultadoSimulado, ids[3]).respostas_marcadas[0]["subject"] == "eca"
        # Rodar de novo não muda mais nada.
        assert recorrigir_simulados.recorrigir(aplicar=True)["simulados"] == 0
