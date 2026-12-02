"""Testes do envio de mensagens ao suporte (POST /api/suporte)."""
from app import create_app
from app.extensions import db
from test_ import app, client, smtp_mock, token_para  # noqa: F401 (fixtures)

QUESTAO = {
    "edicao": 47,
    "numero": 1,
    "posicao": 3,
    "total": 80,
    "modo": "full",
    "enunciado": "Enunciado da questão de teste.",
    "alternativas": {"a": "Primeira", "b": "Segunda", "c": "Terceira", "d": "Quarta"},
    "alternativa_marcada": "b",
    "resposta_revelada": False,
}


def _enviada(servidor):
    assert servidor.send_message.call_count == 1
    return servidor.send_message.call_args.args[0]


def test_erro_na_questao_logado_envia_dados_da_conta_e_da_questao(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    token = token_para(app, app.config["TEST_STUDENT_ID"])

    resposta = client.post(
        "/api/suporte",
        json={"tipo": "questao", "mensagem": "A alternativa B está cortada.",
              "questao": QUESTAO, "pagina": "/simulado"},
        headers={"Authorization": f"Bearer {token}", "User-Agent": "Navegador-Teste"},
    )

    assert resposta.status_code == 200
    email = _enviada(servidor)
    assert email["To"] == "noreply@example.com"
    assert email["Reply-To"] == "aluna@example.com"
    assert "Erro na questão 1 do 47º Exame" in email["Subject"]
    corpo = email.get_body(("plain",)).get_content()
    for trecho in (
        "A alternativa B está cortada.",
        "Usuário: Aluna",
        f"ID da conta: {app.config['TEST_STUDENT_ID']}",
        "Email da conta: aluna@example.com",
        "Simulados salvos: 1",
        "(Brasília)",
        "Edição: 47º Exame",
        "(questão 3 de 80)",
        "Alternativa marcada pelo aluno: B",
        "Enunciado da questão de teste.",
        "B) Segunda",
        "Navegador: Navegador-Teste",
        "Página: /simulado",
    ):
        assert trecho in corpo


def test_suporte_de_visitante_usa_email_de_contato(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    resposta = client.post("/api/suporte", json={
        "tipo": "suporte",
        "mensagem": "Não consigo criar minha conta.",
        "email_contato": "Visitante@Example.com",
    })

    assert resposta.status_code == 200
    email = _enviada(servidor)
    assert email["Reply-To"] == "visitante@example.com"
    assert "(visitante)" in email["Subject"]
    corpo = email.get_body(("plain",)).get_content()
    assert "Usuário: visitante" in corpo
    assert "--- Questão ---" not in corpo


def test_token_invalido_envia_como_visitante(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    resposta = client.post(
        "/api/suporte",
        json={"tipo": "suporte", "mensagem": "Minha sessão caiu no meio da prova."},
        headers={"Authorization": "Bearer token-quebrado"},
    )
    assert resposta.status_code == 200
    assert "Usuário: visitante" in _enviada(servidor).get_body(("plain",)).get_content()


def test_suporte_rejeita_dados_invalidos(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    casos = [
        {"tipo": "outro", "mensagem": "mensagem válida"},
        {"tipo": "suporte", "mensagem": "oi"},
        {"tipo": "suporte", "mensagem": "x" * 2001},
        {"tipo": "suporte", "mensagem": "mensagem válida", "email_contato": "nao-e-email"},
        {"tipo": "questao", "mensagem": "mensagem válida"},
        {"tipo": "questao", "mensagem": "mensagem válida", "questao": {"edicao": 47, "numero": 999}},
        {"tipo": "questao", "mensagem": "mensagem válida", "questao": {"edicao": "47", "numero": 1}},
    ]
    for caso in casos:
        assert client.post("/api/suporte", json=caso).status_code == 400, caso
    assert servidor.send_message.call_count == 0


def test_falha_no_envio_responde_503(client, monkeypatch):
    smtp_mock(monkeypatch, error=OSError("smtp fora do ar"))
    resposta = client.post("/api/suporte", json={"tipo": "suporte", "mensagem": "Ajuda, por favor."})
    assert resposta.status_code == 503


def test_suporte_sem_email_configurado_responde_503(client, monkeypatch):
    fabrica, _ = smtp_mock(monkeypatch)
    monkeypatch.delenv("SMTP_HOST")
    resposta = client.post("/api/suporte", json={"tipo": "suporte", "mensagem": "Ajuda, por favor."})
    assert resposta.status_code == 503
    assert fabrica.call_count == 0


def test_support_email_troca_o_destinatario(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    monkeypatch.setenv("SUPPORT_EMAIL", "suporte@example.com")
    client.post("/api/suporte", json={"tipo": "suporte", "mensagem": "Ajuda, por favor."})
    assert _enviada(servidor)["To"] == "suporte@example.com"


def test_suporte_tem_limite_de_envios(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "")
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setenv("SMTP_USERNAME", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    monkeypatch.setenv("MAIL_FROM", "noreply@example.com")
    _, servidor = smtp_mock(monkeypatch)
    rate_app = create_app({
        "TESTING": True,
        "RATELIMIT_ENABLED": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
    })
    with rate_app.test_client() as rate_client:
        respostas = [
            rate_client.post("/api/suporte", json={"tipo": "suporte", "mensagem": f"Mensagem {i}"})
            for i in range(6)
        ]
    with rate_app.app_context():
        db.session.remove()
        db.drop_all()

    assert [r.status_code for r in respostas[:5]] == [200] * 5
    assert respostas[-1].status_code == 429
    assert servidor.send_message.call_count == 5
