"""Testes do "Escrever email" do painel admin e do link "Parar de receber avisos"."""
import smtplib

from app.extensions import db
from app.models import Comunicado, ComunicadoEnvio, Estudante
from app.texto_formatado import para_html, para_texto
from test_ import app, client, smtp_mock, token_para  # noqa: F401 (fixtures)

EMAIL = {
    "assunto": "Novidades para {nome}",
    "titulo": "Olá, {nome}!",
    "corpo": "Chegou a **47ª edição**.\n\n- Questões novas\n- Veja em https://simu-oab.vercel.app.",
    "botao_texto": "Abrir o site",
    "botao_url": "https://simu-oab.vercel.app",
}


def _auth(app, chave="TEST_ADMIN_ID"):
    return {"Authorization": f"Bearer {token_para(app, app.config[chave])}"}


def _enviados(servidor):
    return [chamada.args[0] for chamada in servidor.send_message.call_args_list]


def _mais_alunos(app, quantidade, aceita=True):
    with app.app_context():
        for i in range(quantidade):
            aluno = Estudante(nome=f"Aluno {i}", email=f"aluno{i}-{int(aceita)}@example.com", aceita_avisos=aceita)
            aluno.set_senha("senha-de-teste")
            db.session.add(aluno)
        db.session.commit()


def _criar(client, app, **extra):
    corpo = {**EMAIL, "publico": "todos", **extra}
    previa = client.post("/api/admin/comunicados/previa", json=corpo, headers=_auth(app))
    assert previa.status_code == 200
    corpo["confirmar_total"] = previa.get_json()["destinatarios"]
    resposta = client.post("/api/admin/comunicados", json=corpo, headers=_auth(app))
    assert resposta.status_code == 201, resposta.get_json()
    return resposta.get_json()["comunicado"]


def test_texto_formatado_escapa_html_e_so_aceita_links_https():
    html = para_html("<script>x</script> **forte** [site](javascript:alert(1)) [ok](https://a.b/c)")
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<strong>forte</strong>" in html
    assert 'href="javascript' not in html
    assert 'href="https://a.b/c"' in html
    assert "<ul" in para_html("- um\n- dois")
    assert para_texto("Veja [o site](https://a.b) **já**") == "Veja o site (https://a.b) já"


def test_so_admin_usa_o_escrever_email(client, app):
    corpo = {**EMAIL, "publico": "todos"}
    for rota in ("/api/admin/comunicados/previa", "/api/admin/comunicados", "/api/admin/comunicados/teste"):
        assert client.post(rota, json=corpo, headers=_auth(app, "TEST_STUDENT_ID")).status_code == 403
        assert client.post(rota, json=corpo).status_code == 401


def test_previa_conta_destinatarios_e_pula_quem_nao_quer_avisos(client, app):
    _mais_alunos(app, 2)
    _mais_alunos(app, 1, aceita=False)
    resposta = client.post(
        "/api/admin/comunicados/previa", json={**EMAIL, "publico": "todos"}, headers=_auth(app),
    )
    dados = resposta.get_json()
    # admin + aluna + 2 alunos; 1 ficou de fora
    assert dados["destinatarios"] == 4
    assert dados["ignorados"] == 1
    assert dados["assunto"] == "Novidades para Admin"
    assert "47ª edição</strong>" in dados["html"]
    assert "Parar de receber" in dados["html"]
    assert dados["cota"]["limite_24h"] == 400


def test_validacao_do_conteudo(client, app):
    casos = [
        {**EMAIL, "assunto": ""},
        {**EMAIL, "corpo": "  "},
        {**EMAIL, "assunto": "linha\nquebrada"},
        {**EMAIL, "botao_url": ""},
        {**EMAIL, "botao_url": "http://inseguro.com"},
        {**EMAIL, "corpo": "x" * 10001},
    ]
    for caso in casos:
        resposta = client.post("/api/admin/comunicados/previa", json={**caso, "publico": "todos"}, headers=_auth(app))
        assert resposta.status_code == 400, caso


def test_criar_exige_o_total_confirmado(client, app):
    corpo = {**EMAIL, "publico": "todos", "confirmar_total": 99}
    resposta = client.post("/api/admin/comunicados", json=corpo, headers=_auth(app))
    assert resposta.status_code == 409
    assert resposta.get_json()["destinatarios"] == 2


def test_envio_em_lotes_individual_com_descadastro(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    _mais_alunos(app, 12)
    comunicado = _criar(client, app)
    assert comunicado["total"] == 14

    primeira = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert primeira["situacao"] == "continua"
    assert primeira["comunicado"]["enviados"] == 10
    segunda = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert segunda["situacao"] == "fim"
    assert segunda["comunicado"]["status"] == "concluido"
    assert segunda["comunicado"]["enviados"] == 14

    mensagens = _enviados(servidor)
    assert len(mensagens) == 14
    # Cada um recebe o seu, sem cópia para os outros.
    assert all("," not in m["To"] and m["Cc"] is None and m["Bcc"] is None for m in mensagens)
    da_aluna = next(m for m in mensagens if m["To"] == "aluna@example.com")
    assert da_aluna["Subject"] == "Novidades para Aluna"
    assert da_aluna["List-Unsubscribe"].startswith("<http://localhost/api/avisos?t=")
    assert da_aluna["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    texto = da_aluna.get_body(("plain",)).get_content()
    assert "Olá, Aluna!" in texto and "http://localhost:5173/avisos?t=" in texto

    # Terceira chamada não manda nada de novo.
    client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app))
    assert len(_enviados(servidor)) == 14


def test_limite_de_24_horas(client, app, monkeypatch):
    monkeypatch.setenv("AVISOS_LIMITE_24H", "3")
    _, servidor = smtp_mock(monkeypatch)
    _mais_alunos(app, 3)
    comunicado = _criar(client, app)
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert resposta["comunicado"]["enviados"] == 3
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert resposta["situacao"] == "limite"
    assert resposta["cota"]["disponiveis"] == 0
    assert resposta["cota"]["libera_em"]
    assert resposta["comunicado"]["pendentes"] == 2
    assert len(_enviados(servidor)) == 3


def test_alunos_selecionados_e_falha_de_conexao_volta_para_a_fila(client, app, monkeypatch):
    smtp_mock(monkeypatch, error=OSError("sem rede"))
    aluna = app.config["TEST_STUDENT_ID"]
    comunicado = _criar(client, app, publico="selecionados", estudante_ids=[aluna])
    assert comunicado["total"] == 1
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app))
    assert resposta.status_code == 503
    assert resposta.get_json()["comunicado"]["pendentes"] == 1

    _, servidor = smtp_mock(monkeypatch)
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app))
    assert resposta.get_json()["situacao"] == "fim"
    mensagem = _enviados(servidor)[0]
    assert "mensagem do suporte" in mensagem.get_body(("plain",)).get_content()


def test_destinatario_recusado_conta_como_falha(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    servidor.send_message.side_effect = [None, smtplib.SMTPRecipientsRefused({})]
    comunicado = _criar(client, app)
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert resposta["comunicado"]["enviados"] == 1
    assert resposta["comunicado"]["falhas"] == 1
    assert resposta["situacao"] == "fim"


def test_selecionados_pode_incluir_quem_nao_quer_avisos(client, app):
    aluna = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.get(Estudante, aluna).aceita_avisos = False
        db.session.commit()
    base = {**EMAIL, "publico": "selecionados", "estudante_ids": [aluna]}
    sem = client.post("/api/admin/comunicados/previa", json=base, headers=_auth(app)).get_json()
    assert sem["destinatarios"] == 0 and sem["ignorados"] == 1
    com = client.post(
        "/api/admin/comunicados/previa", json={**base, "incluir_sem_avisos": True}, headers=_auth(app),
    ).get_json()
    assert com["destinatarios"] == 1


def test_cancelar_tira_da_fila(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    comunicado = _criar(client, app)
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/cancelar", headers=_auth(app))
    assert resposta.get_json()["comunicado"]["status"] == "cancelado"
    client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app))
    assert _enviados(servidor) == []
    lista = client.get("/api/admin/comunicados", headers=_auth(app)).get_json()
    assert lista["comunicados"][0]["status"] == "cancelado"


def test_quem_desliga_avisos_no_meio_do_envio_nao_recebe(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    comunicado = _criar(client, app)
    with app.app_context():
        db.session.get(Estudante, app.config["TEST_STUDENT_ID"]).aceita_avisos = False
        db.session.commit()
    resposta = client.post(f"/api/admin/comunicados/{comunicado['id']}/lote", headers=_auth(app)).get_json()
    assert [m["To"] for m in _enviados(servidor)] == ["admin@example.com"]
    assert resposta["comunicado"]["ignorados"] == 1


def test_link_de_descadastro_e_preferencia_no_perfil(client, app):
    from app.routes.comunicados import token_de_avisos

    aluna = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        token = token_de_avisos(aluna)
    assert client.get(f"/api/avisos?t={token}").get_json() == {"aceita_avisos": True}
    assert client.get("/api/avisos?t=falso").status_code == 404
    # Clique de um só toque do Gmail (token na URL, corpo de formulário).
    resposta = client.post(f"/api/avisos?t={token}", data="List-Unsubscribe=One-Click")
    assert resposta.get_json() == {"aceita_avisos": False}
    perfil = client.get("/api/perfil", headers=_auth(app, "TEST_STUDENT_ID")).get_json()
    assert perfil["aceita_avisos"] is False

    resposta = client.patch(
        "/api/perfil", json={"aceita_avisos": True}, headers=_auth(app, "TEST_STUDENT_ID"),
    )
    assert resposta.status_code == 200
    assert client.post("/api/avisos", json={"t": token, "aceita_avisos": "sim"}).status_code == 400
    with app.app_context():
        assert db.session.get(Estudante, aluna).aceita_avisos is True


def test_teste_vai_so_para_o_admin(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    resposta = client.post(
        "/api/admin/comunicados/teste", json={**EMAIL, "publico": "todos"}, headers=_auth(app),
    )
    assert resposta.status_code == 200
    mensagem = _enviados(servidor)[0]
    assert mensagem["To"] == "admin@example.com"
    assert mensagem["Subject"].startswith("[Teste] Novidades para Admin")
    with app.app_context():
        assert Comunicado.query.count() == 0
        assert ComunicadoEnvio.query.count() == 0
