"""Testes dos direitos do titular: baixar meus dados e excluir a própria conta."""
from app.extensions import db
from app.models import Estudante, Presenca, RespostaRevisao, ResultadoSimulado
from test_ import app, client, token_para  # noqa: F401 (fixtures)


def _auth(app, estudante_id):
    return {"Authorization": f"Bearer {token_para(app, estudante_id)}"}


def test_exportar_dados_exige_login(client):
    assert client.get("/api/perfil/dados").status_code == 401


def test_exportar_dados_traz_conta_e_simulados(client, app):
    aluna = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.add(RespostaRevisao(
            estudante_id=aluna, edicao_prova=47, question_id=1,
            materia="etica", alternativa_marcada="b", acertou=False,
        ))
        db.session.commit()

    resposta = client.get("/api/perfil/dados", headers=_auth(app, aluna))

    assert resposta.status_code == 200
    assert "attachment" in resposta.headers["Content-Disposition"]
    assert resposta.headers["Cache-Control"] == "no-store"
    dados = resposta.get_json()
    assert dados["conta"]["email"] == "aluna@example.com"
    assert dados["conta"]["nome"] == "Aluna"
    assert "senha_hash" not in str(dados)
    assert len(dados["simulados"]) == 1
    assert dados["simulados"][0]["edicao"] == 47
    assert dados["revisao_de_erros"][0]["alternativa_marcada"] == "b"


def test_exportar_dados_nao_mostra_dados_de_outros(client, app):
    admin = app.config["TEST_ADMIN_ID"]
    dados = client.get("/api/perfil/dados", headers=_auth(app, admin)).get_json()
    assert dados["conta"]["email"] == "admin@example.com"
    assert dados["simulados"] == []


def test_excluir_conta_exige_senha(client, app):
    aluna = app.config["TEST_STUDENT_ID"]
    resposta = client.delete("/api/perfil", json={}, headers=_auth(app, aluna))
    assert resposta.status_code == 400

    resposta = client.delete(
        "/api/perfil", json={"senha_atual": "errada"}, headers=_auth(app, aluna)
    )
    assert resposta.status_code == 401
    with app.app_context():
        assert not db.session.get(Estudante, aluna).is_deleted


def test_excluir_conta_apaga_dados_e_derruba_sessao(client, app):
    aluna = app.config["TEST_STUDENT_ID"]
    headers = _auth(app, aluna)
    with app.app_context():
        db.session.add(Presenca(session_id="0" * 8 + "-0000-4000-8000-" + "0" * 12, estudante_id=aluna))
        db.session.add(RespostaRevisao(
            estudante_id=aluna, edicao_prova=47, question_id=1,
            materia="etica", alternativa_marcada="b", acertou=False,
        ))
        db.session.commit()

    resposta = client.delete(
        "/api/perfil", json={"senha_atual": "senha-de-teste"}, headers=headers
    )

    assert resposta.status_code == 200
    with app.app_context():
        conta = db.session.get(Estudante, aluna)
        assert conta.is_deleted
        assert conta.nome == f"userdeleted{aluna}"
        assert "aluna" not in conta.email
        assert conta.nome_original is None
        assert conta.email_original is None
        assert ResultadoSimulado.query.filter_by(estudante_id=aluna).count() == 0
        assert RespostaRevisao.query.filter_by(estudante_id=aluna).count() == 0
        assert Presenca.query.filter_by(estudante_id=aluna).count() == 0
    # O token antigo deixa de funcionar e o email fica livre para novo cadastro.
    assert client.get("/api/perfil", headers=headers).status_code in (401, 404)
    login = client.post(
        "/api/login", json={"email": "aluna@example.com", "senha": "senha-de-teste"}
    )
    assert login.status_code == 401


def test_conta_google_confirma_pelo_email(client, app):
    aluna = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.get(Estudante, aluna).google_sub = "google-123"
        db.session.commit()
    headers = _auth(app, aluna)

    errado = client.delete(
        "/api/perfil", json={"confirmacao_email": "outro@example.com"}, headers=headers
    )
    assert errado.status_code == 400

    certo = client.delete(
        "/api/perfil", json={"confirmacao_email": " Aluna@Example.com "}, headers=headers
    )
    assert certo.status_code == 200


def test_ultimo_admin_nao_se_exclui(client, app):
    admin = app.config["TEST_ADMIN_ID"]
    resposta = client.delete(
        "/api/perfil", json={"senha_atual": "senha-de-teste"}, headers=_auth(app, admin)
    )
    assert resposta.status_code == 409
