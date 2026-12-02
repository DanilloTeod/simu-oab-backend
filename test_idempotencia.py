"""Envios repetidos com a mesma Idempotency-Key são salvos uma vez só."""
from app.extensions import db
from app.models import EnvioProcessado, RespostaRevisao, ResultadoSimulado
from test_ import app, client, token_para  # noqa: F401 (fixtures)

SIMULADO = {
    "edition": "47",
    "total_questions": 1,
    "score": 1,
    "answers": [{"question_id": 1, "selected_option": "a"}],
}


def _headers(app, chave=None):
    headers = {"Authorization": f"Bearer {token_para(app, app.config['TEST_STUDENT_ID'])}"}
    if chave:
        headers["Idempotency-Key"] = chave
    return headers


def _simulados(app):
    with app.app_context():
        return ResultadoSimulado.query.filter_by(
            estudante_id=app.config["TEST_STUDENT_ID"]
        ).count()


def test_mesma_chave_salva_o_simulado_uma_vez(client, app):
    antes = _simulados(app)
    chave = "3f1c2a9e-8d4b-4c11-9f0e-1a2b3c4d5e6f"

    primeira = client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, chave))
    segunda = client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, chave))

    assert primeira.status_code == 201
    assert segunda.status_code == 201
    assert segunda.get_json() == primeira.get_json()
    assert segunda.headers.get("Idempotent-Replayed") == "true"
    assert "Idempotent-Replayed" not in primeira.headers
    assert _simulados(app) == antes + 1


def test_chaves_diferentes_salvam_dois_simulados(client, app):
    antes = _simulados(app)
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, "chave-numero-um"))
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, "chave-numero-dois"))
    assert _simulados(app) == antes + 2


def test_sem_chave_continua_como_antes(client, app):
    antes = _simulados(app)
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app))
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app))
    assert _simulados(app) == antes + 2


def test_chave_invalida_e_recusada(client, app):
    resposta = client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, "curta"))
    assert resposta.status_code == 400


def test_envio_invalido_nao_guarda_a_chave(client, app):
    resposta = client.post(
        "/api/simulados/salvar", json={"edition": "47"}, headers=_headers(app, "chave-de-envio-ruim"),
    )
    assert resposta.status_code == 400
    with app.app_context():
        assert EnvioProcessado.query.count() == 0


def test_chave_e_separada_por_aluno(client, app):
    chave = "chave-compartilhada-123"
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, chave))
    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}", "Idempotency-Key": chave}
    resposta = client.post("/api/simulados/salvar", json=SIMULADO, headers=admin)
    assert resposta.status_code == 201
    assert "Idempotent-Replayed" not in resposta.headers
    with app.app_context():
        assert ResultadoSimulado.query.filter_by(estudante_id=app.config["TEST_ADMIN_ID"]).count() == 1


def test_mesma_chave_salva_a_revisao_uma_vez(client, app):
    corpo = {"answers": [{"edition": 47, "question_id": 1, "selected_option": "b"}]}
    chave = "revisao-0001-abcdef"
    primeira = client.post("/api/revisao/salvar", json=corpo, headers=_headers(app, chave))
    segunda = client.post("/api/revisao/salvar", json=corpo, headers=_headers(app, chave))
    assert primeira.status_code == 201, primeira.get_json()
    assert segunda.get_json() == primeira.get_json()
    with app.app_context():
        assert RespostaRevisao.query.count() == 1


def test_apagar_historico_apaga_as_chaves(client, app):
    client.post("/api/simulados/salvar", json=SIMULADO, headers=_headers(app, "chave-para-apagar"))
    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}
    resposta = client.delete(f"/api/admin/users/{app.config['TEST_STUDENT_ID']}/history", headers=admin)
    assert resposta.status_code == 200, resposta.get_json()
    with app.app_context():
        assert EnvioProcessado.query.count() == 0
        db.session.remove()
