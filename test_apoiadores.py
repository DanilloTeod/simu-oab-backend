"""Testes do "Já fiz meu Pix" e do agradecimento enviado pelo painel admin."""
from app.extensions import db
from app.models import Apoiador, Estudante
from test_ import app, client, smtp_mock, token_para  # noqa: F401 (fixtures)
from test_apoio import CONFIG

AVISO = {"nome": "Maria Silva", "email": "Maria@Example.com", "valor": "10,50", "mensagem": "Valeu!"}


def _auth(app, chave):
    return {"Authorization": f"Bearer {token_para(app, app.config[chave])}"}


def _ligar_pix(client, app):
    assert client.put("/api/admin/apoio", json=CONFIG, headers=_auth(app, "TEST_ADMIN_ID")).status_code == 200


def _enviados(servidor):
    return [chamada.args[0] for chamada in servidor.send_message.call_args_list]


def test_aviso_so_funciona_com_o_pix_ligado(client):
    resposta = client.post("/api/apoio/confirmacao", json=AVISO)
    assert resposta.status_code == 404


def test_aviso_grava_e_avisa_o_suporte(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    resposta = client.post("/api/apoio/confirmacao", json=AVISO)
    assert resposta.status_code == 201

    with app.app_context():
        apoiador = Apoiador.query.one()
        assert apoiador.email == "maria@example.com"
        assert apoiador.valor == 10.5
        assert apoiador.estudante_id is None
    aviso = _enviados(servidor)[-1]
    assert aviso["Subject"] == "[Simu OAB] Novo apoio informado: Maria Silva"
    assert aviso["Reply-To"] == "maria@example.com"
    assert "R$ 10,50" in aviso.get_body(("plain",)).get_content()
    assert "http://localhost:5173/admin?aba=apoio" in aviso.get_body(("html",)).get_content()


def test_aviso_repetido_atualiza_so_o_pedido_da_propria_conta(client, app, monkeypatch):
    smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    client.post("/api/apoio/confirmacao", json=AVISO)
    aluno = _auth(app, "TEST_STUDENT_ID")
    client.post("/api/apoio/confirmacao", json=AVISO, headers=aluno)
    client.post(
        "/api/apoio/confirmacao",
        json={**AVISO, "valor": 20},
        headers=aluno,
    )
    with app.app_context():
        id_aluna = app.config["TEST_STUDENT_ID"]
        apoiador = Apoiador.query.filter_by(estudante_id=id_aluna).one()
        assert apoiador.valor == 20
        visitante = Apoiador.query.filter_by(estudante_id=None).one()
        assert visitante.id != apoiador.id


def test_aviso_valida_os_campos(client, app, monkeypatch):
    smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    assert client.post("/api/apoio/confirmacao", json={**AVISO, "email": "x"}).status_code == 400
    assert client.post("/api/apoio/confirmacao", json={**AVISO, "nome": " "}).status_code == 400
    resposta = client.post("/api/apoio/confirmacao", json={**AVISO, "valor": "abc"})
    assert resposta.status_code == 400
    assert "valor" in resposta.get_json()["erro"]


def test_admin_lista_e_envia_o_agradecimento_com_logo_e_imagem(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    client.post("/api/apoio/confirmacao", json=AVISO)
    admin = _auth(app, "TEST_ADMIN_ID")

    lista = client.get("/api/admin/apoiadores", headers=admin).get_json()
    assert lista["pendentes"] == 1
    apoiador = lista["apoiadores"][0]
    assert apoiador["agradecido_em"] is None

    resposta = client.post(f"/api/admin/apoiadores/{apoiador['id']}/agradecer", headers=admin)
    assert resposta.status_code == 200
    assert resposta.get_json()["apoiador"]["agradecido_em"]

    email = _enviados(servidor)[-1]
    assert email["To"] == "maria@example.com"
    assert email["Subject"] == "Obrigado por apoiar o Simu OAB 💙"
    assert "Olá, Maria!" in email.get_body(("plain",)).get_content()
    html = email.get_body(("html",)).get_content()
    assert "cid:logo-simu-oab" in html and "cid:agradecimento-simu-oab" in html
    imagens = {parte["Content-ID"]: parte.get_content_type() for parte in email.walk() if parte["Content-ID"]}
    assert imagens == {"<logo-simu-oab>": "image/png", "<agradecimento-simu-oab>": "image/jpeg"}

    # Já agradecido: só reenvia se pedir.
    assert client.post(f"/api/admin/apoiadores/{apoiador['id']}/agradecer", headers=admin).status_code == 409
    resposta = client.post(
        f"/api/admin/apoiadores/{apoiador['id']}/agradecer", json={"reenviar": True}, headers=admin,
    )
    assert resposta.get_json()["apoiador"]["envios"] == 2
    assert client.get("/api/admin/apoiadores", headers=admin).get_json()["pendentes"] == 0


def test_falha_no_envio_nao_marca_como_agradecido(client, app, monkeypatch):
    smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    client.post("/api/apoio/confirmacao", json=AVISO)
    smtp_mock(monkeypatch, error=OSError("smtp fora"))
    admin = _auth(app, "TEST_ADMIN_ID")
    apoiador_id = client.get("/api/admin/apoiadores", headers=admin).get_json()["apoiadores"][0]["id"]
    assert client.post(f"/api/admin/apoiadores/{apoiador_id}/agradecer", headers=admin).status_code == 503
    with app.app_context():
        assert db.session.get(Apoiador, apoiador_id).agradecido_em is None


def test_so_admin_ve_e_mexe_nos_apoiadores(client, app):
    aluno = _auth(app, "TEST_STUDENT_ID")
    assert client.get("/api/admin/apoiadores", headers=aluno).status_code == 403
    assert client.post("/api/admin/apoiadores/1/agradecer", headers=aluno).status_code == 403
    assert client.delete("/api/admin/apoiadores/1", headers=aluno).status_code == 403
    assert client.get("/api/admin/apoiadores/previa-email", headers=aluno).status_code == 403


def test_admin_remove_aviso_e_ve_previa(client, app, monkeypatch):
    smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    client.post("/api/apoio/confirmacao", json=AVISO)
    admin = _auth(app, "TEST_ADMIN_ID")
    apoiador_id = client.get("/api/admin/apoiadores", headers=admin).get_json()["apoiadores"][0]["id"]
    assert client.delete(f"/api/admin/apoiadores/{apoiador_id}", headers=admin).status_code == 200
    assert client.get("/api/admin/apoiadores", headers=admin).get_json()["apoiadores"] == []

    previa = client.get("/api/admin/apoiadores/previa-email?nome=Jo%C3%A3o", headers=admin).get_json()
    assert "Olá, João!" in previa["html"]
    assert "data:image/png;base64," in previa["html"]
    assert "cid:" not in previa["html"]


def test_dados_do_aluno_incluem_e_exclusao_apaga_os_avisos(client, app, monkeypatch):
    smtp_mock(monkeypatch)
    _ligar_pix(client, app)
    aluno = _auth(app, "TEST_STUDENT_ID")
    with app.app_context():
        email = db.session.get(Estudante, app.config["TEST_STUDENT_ID"]).email
    client.post("/api/apoio/confirmacao", json={**AVISO, "email": email, "valor": "5,00"})
    client.post("/api/apoio/confirmacao", json={**AVISO, "email": email}, headers=aluno)

    dados = client.get("/api/perfil/dados", headers=aluno).get_json()
    assert len(dados["apoios_via_pix_informados"]) == 1
    assert dados["apoios_via_pix_informados"][0]["valor_informado"] == 10.5

    with app.app_context():
        from app.routes.admin import excluir_conta
        excluir_conta(db.session.get(Estudante, app.config["TEST_STUDENT_ID"]), apagar_simulados=True)
        db.session.commit()
        assert Apoiador.query.one().estudante_id is None


def test_todos_os_emails_levam_a_logo(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    client.post("/api/senha/recuperar", json={"email": "aluna@example.com"})
    client.post("/api/suporte", json={"tipo": "suporte", "mensagem": "Olá, suporte!"})
    enviados = _enviados(servidor)
    assert len(enviados) == 2
    for email in enviados:
        assert "cid:logo-simu-oab" in email.get_body(("html",)).get_content()


def test_admin_ve_e_envia_teste_de_cada_modelo_de_email(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    admin = _auth(app, "TEST_ADMIN_ID")
    lista = client.get("/api/admin/emails", headers=admin).get_json()
    ids = [modelo["id"] for modelo in lista["modelos"]]
    assert ids[0] == "agradecimento" and len(ids) == 6
    assert lista["seu_email"] == "admin@example.com"

    for modelo_id in ids:
        previa = client.get(f"/api/admin/emails/{modelo_id}/previa", headers=admin).get_json()
        assert "data:image/png;base64," in previa["html"] and "cid:" not in previa["html"]
        resposta = client.post(f"/api/admin/emails/{modelo_id}/teste", headers=admin)
        assert resposta.status_code == 200, modelo_id

    enviados = _enviados(servidor)
    assert len(enviados) == 6
    assert all(email["To"] == "admin@example.com" for email in enviados)
    assert all(email["Subject"].startswith("[Teste] ") for email in enviados)
    assert client.get("/api/admin/emails/nada/previa", headers=admin).status_code == 404


def test_so_admin_usa_os_emails_de_teste(client, app):
    aluno = _auth(app, "TEST_STUDENT_ID")
    assert client.get("/api/admin/emails", headers=aluno).status_code == 403
    assert client.post("/api/admin/emails/agradecimento/teste", headers=aluno).status_code == 403


def test_teste_de_email_vai_para_o_endereco_escolhido(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    admin = _auth(app, "TEST_ADMIN_ID")
    resposta = client.post("/api/admin/emails/agradecimento/teste", json={"para": " outro@example.com "}, headers=admin)
    assert resposta.status_code == 200
    assert _enviados(servidor)[-1]["To"] == "outro@example.com"
    assert client.post("/api/admin/emails/agradecimento/teste", json={"para": "x"}, headers=admin).status_code == 400


def test_email_do_codigo_tem_botao_que_preenche_o_codigo(client, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    client.post("/api/cadastro", json={"nome": "Ana Souza", "email": "Ana@Example.com", "senha": "senha-forte-1"})
    email = _enviados(servidor)[-1]
    html = email.get_body(("html",)).get_content()
    texto = email.get_body(("plain",)).get_content()
    codigo = email["Subject"].rsplit(" ", 1)[-1]
    link = f"http://localhost:5173/cadastro#email=ana%40example.com&amp;codigo={codigo}"
    assert link in html and "Confirmar minha conta" in html
    assert link.replace("&amp;", "&") in texto
    assert "user-select:all" in html
