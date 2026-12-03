"""Testes das novidades do site (página pública + aba do admin)."""
from app.novidades_iniciais import NOVIDADES_INICIAIS
from test_ import app, client, token_para  # noqa: F401 (fixtures)


def _auth(app, chave):
    return {"Authorization": f"Bearer {token_para(app, app.config[chave])}"}


NOVA = {
    "data": "2026-12-10",
    "tipo": "novo",
    "titulo": "Busca de questões",
    "texto": "Ache uma questão pelo número ou pelo enunciado.",
    "itens": ["  Pelo número  ", "", "Pelo enunciado"],
    "link_to": "/",
    "link_label": "Experimentar",
}


def test_lista_publica_vem_com_as_iniciais_em_ordem(client):
    resposta = client.get("/api/novidades")
    assert resposta.status_code == 200
    corpo = resposta.get_json()
    assert len(corpo["novidades"]) == len(NOVIDADES_INICIAIS)
    assert corpo["novidades"][0]["titulo"] == NOVIDADES_INICIAIS[0]["titulo"]
    datas = [item["data"] for item in corpo["novidades"]]
    assert datas == sorted(datas, reverse=True)
    assert corpo["ultima"] == datas[0]
    assert "publicada" not in corpo["novidades"][0]
    assert "max-age=300" in resposta.headers["Cache-Control"]

    resumo = client.get("/api/novidades?resumo=1").get_json()
    assert resumo == {"ultima": datas[0]}


def test_admin_cria_edita_e_apaga(client, app):
    admin = _auth(app, "TEST_ADMIN_ID")
    resposta = client.post("/api/admin/novidades", json=NOVA, headers=admin)
    assert resposta.status_code == 201
    criada = resposta.get_json()
    assert criada["itens"] == ["Pelo número", "Pelo enunciado"]
    assert criada["link"] == {"to": "/", "label": "Experimentar"}

    publica = client.get("/api/novidades").get_json()
    assert publica["novidades"][0]["id"] == criada["id"]
    assert publica["ultima"] == "2026-12-10"

    rascunho = {**NOVA, "titulo": "Ainda em teste", "publicada": False}
    resposta = client.put(f"/api/admin/novidades/{criada['id']}", json=rascunho, headers=admin)
    assert resposta.status_code == 200
    publica = client.get("/api/novidades").get_json()
    assert all(item["id"] != criada["id"] for item in publica["novidades"])
    assert publica["ultima"] != "2026-12-10"
    lista_admin = client.get("/api/admin/novidades", headers=admin).get_json()["novidades"]
    assert lista_admin[0]["titulo"] == "Ainda em teste"
    assert lista_admin[0]["publicada"] is False

    assert client.delete(f"/api/admin/novidades/{criada['id']}", headers=admin).status_code == 200
    assert client.delete(f"/api/admin/novidades/{criada['id']}", headers=admin).status_code == 404


def test_apagar_todas_nao_traz_as_iniciais_de_volta(client, app):
    admin = _auth(app, "TEST_ADMIN_ID")
    for item in client.get("/api/admin/novidades", headers=admin).get_json()["novidades"]:
        client.delete(f"/api/admin/novidades/{item['id']}", headers=admin)
    corpo = client.get("/api/novidades").get_json()
    assert corpo == {"ultima": None, "novidades": []}


def test_validacao(client, app):
    admin = _auth(app, "TEST_ADMIN_ID")
    casos = [
        {**NOVA, "tipo": "outro"},
        {**NOVA, "titulo": "  "},
        {**NOVA, "data": "03/12/2026"},
        {**NOVA, "link_to": "https://site-estranho.com"},
        {**NOVA, "link_to": "//site-estranho.com"},
        {**NOVA, "link_label": ""},
        {**NOVA, "itens": ["x"] * 11},
        {**NOVA, "publicada": "sim"},
    ]
    for dados in casos:
        resposta = client.post("/api/admin/novidades", json=dados, headers=admin)
        assert resposta.status_code == 400, dados
        assert resposta.get_json()["erro"]


def test_aluno_comum_nao_edita(client, app):
    aluno = _auth(app, "TEST_STUDENT_ID")
    assert client.get("/api/admin/novidades", headers=aluno).status_code == 403
    assert client.post("/api/admin/novidades", json=NOVA, headers=aluno).status_code == 403
    assert client.post("/api/admin/novidades", json=NOVA).status_code == 401
