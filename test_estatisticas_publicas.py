"""Números públicos da página inicial (GET /api/estatisticas/publicas)."""
from app.extensions import db
from app.models import RespostaRevisao, ResultadoSimulado
from app.routes import simulados
from test_ import app, client  # noqa: F401 (fixtures)


def _limpar_cache():
    simulados._cache_publico.update(valor=None, expira_em=0.0)


def test_soma_questoes_de_simulados_e_revisoes_sem_login(client, app):
    _limpar_cache()
    with app.app_context():
        aluno = app.config["TEST_STUDENT_ID"]
        db.session.add(ResultadoSimulado(estudante_id=aluno, edicao_prova=47, questoes_totais=10,
                                         questoes_corretas=6, respostas_marcadas=[]))
        db.session.add(RespostaRevisao(estudante_id=aluno, edicao_prova=47, question_id=1,
                                       materia="etica", alternativa_marcada="a", acertou=True))
        db.session.commit()
        esperado_simulados = ResultadoSimulado.query.count()
        esperado_questoes = sum(s.questoes_totais for s in ResultadoSimulado.query) + RespostaRevisao.query.count()

    resposta = client.get("/api/estatisticas/publicas")

    assert resposta.status_code == 200
    assert resposta.get_json() == {
        "questions_solved": esperado_questoes,
        "completed_simulations": esperado_simulados,
    }
    assert "max-age=600" in resposta.headers["Cache-Control"]


def test_guarda_o_resultado_na_memoria(client, app):
    _limpar_cache()
    primeira = client.get("/api/estatisticas/publicas").get_json()
    with app.app_context():
        db.session.add(ResultadoSimulado(estudante_id=app.config["TEST_STUDENT_ID"], edicao_prova=47,
                                         questoes_totais=80, questoes_corretas=40, respostas_marcadas=[]))
        db.session.commit()

    assert client.get("/api/estatisticas/publicas").get_json() == primeira
    _limpar_cache()
    assert client.get("/api/estatisticas/publicas").get_json()["questions_solved"] == primeira["questions_solved"] + 80
