"""Testes da hierarquia do painel admin: owners, administradores e cargos."""
from datetime import datetime, timezone

from app.extensions import db
from app.models import Estudante
from test_ import app, client, token_para  # noqa: F401 (fixtures)


def _auth(app, estudante_id):
    return {"Authorization": f"Bearer {token_para(app, estudante_id)}"}


def _owner(app):
    # Na fixture, admin@example.com está em ADMIN_EMAILS (owner sem OWNER_EMAILS).
    return _auth(app, app.config["TEST_ADMIN_ID"])


def _nova_conta(app, nome, email, is_admin=False):
    with app.app_context():
        conta = Estudante(
            nome=nome, email=email, is_admin=is_admin,
            last_activity_at=datetime.now(timezone.utc),
        )
        conta.set_senha("senha-de-teste")
        db.session.add(conta)
        db.session.commit()
        return conta.id


def _criar_cargo(client, app, nome, permissoes):
    resposta = client.post(
        "/api/admin/cargos", headers=_owner(app),
        json={"nome": nome, "permissoes": permissoes},
    )
    assert resposta.status_code == 201, resposta.get_json()
    return resposta.get_json()["cargo"]["id"]


def _dar_cargo(client, app, estudante_id, cargo, headers=None):
    return client.patch(
        f"/api/admin/users/{estudante_id}/role",
        headers=headers or _owner(app),
        json={"cargo": cargo},
    )


def test_owner_cria_cargo_e_da_para_aluno(client, app):
    cargo_id = _criar_cargo(client, app, "Suporte", ["emails", "apoiadores", "emails"])
    aluna = app.config["TEST_STUDENT_ID"]
    resposta = _dar_cargo(client, app, aluna, cargo_id)
    assert resposta.status_code == 200
    assert resposta.get_json()["role"] == {
        "tipo": "cargo", "cargo_id": cargo_id, "cargo_nome": "Suporte",
    }

    painel = client.get("/api/admin/dashboard", headers=_auth(app, aluna))
    assert painel.status_code == 200
    dados = painel.get_json()
    assert dados["access"] == {"owner": False, "areas": ["apoiadores", "emails"]}
    assert "summary" not in dados and "deleted_students" not in dados
    # Emails precisa da lista de alunos, mas sem simulados.
    assert "simulations" not in dados["students"][0]

    lista = client.get("/api/admin/cargos", headers=_owner(app)).get_json()
    assert lista["cargos"][0]["membros"][0]["id"] == aluna
    assert [p["email"] for p in lista["owners"]] == ["admin@example.com"]


def test_cargo_so_abre_as_areas_marcadas(client, app):
    cargo_id = _criar_cargo(client, app, "Pix", ["apoio"])
    aluna = app.config["TEST_STUDENT_ID"]
    _dar_cargo(client, app, aluna, cargo_id)
    cabecalhos = _auth(app, aluna)

    assert client.get("/api/admin/apoio", headers=cabecalhos).status_code == 200
    assert client.get("/api/admin/apoiadores", headers=cabecalhos).status_code == 403
    assert client.get("/api/admin/emails", headers=cabecalhos).status_code == 403
    assert client.get("/api/admin/cargos", headers=cabecalhos).status_code == 403
    assert client.post("/api/admin/users", headers=cabecalhos, json={
        "nome": "X", "email": "x@example.com", "senha": "senha-segura",
    }).status_code == 403

    login = client.post("/api/login", json={
        "email": "aluna@example.com", "senha": "senha-de-teste",
    })
    assert login.get_json()["is_admin"] is True


def test_so_owner_muda_cargos(client, app):
    admin_comum = _nova_conta(app, "Admin comum", "comum@example.com", is_admin=True)
    aluna = app.config["TEST_STUDENT_ID"]
    cabecalhos = _auth(app, admin_comum)

    assert _dar_cargo(client, app, aluna, "admin", cabecalhos).status_code == 403
    assert client.post(
        "/api/admin/cargos", headers=cabecalhos, json={"nome": "A", "permissoes": []},
    ).status_code == 403
    assert client.post("/api/admin/users", headers=cabecalhos, json={
        "nome": "Y", "email": "y@example.com", "senha": "senha-segura", "is_admin": True,
    }).status_code == 403
    # Administrador comum continua vendo todas as áreas.
    painel = client.get("/api/admin/dashboard", headers=cabecalhos).get_json()
    assert painel["access"]["owner"] is False
    assert "summary" in painel and "students" in painel


def test_cargo_alunos_nao_mexe_em_contas_do_painel(client, app):
    cargo_id = _criar_cargo(client, app, "Monitor", ["alunos", "excluir_contas"])
    monitor = _nova_conta(app, "Monitor", "monitor@example.com")
    _dar_cargo(client, app, monitor, cargo_id)
    cabecalhos = _auth(app, monitor)
    owner_id = app.config["TEST_ADMIN_ID"]

    assert client.patch(
        f"/api/admin/users/{owner_id}", headers=cabecalhos, json={"senha": "outra-senha-123"},
    ).status_code == 403
    assert client.delete(
        f"/api/admin/users/{owner_id}?simulados=manter", headers=cabecalhos,
    ).status_code == 403
    assert client.put(
        f"/api/admin/users/{owner_id}/themes", headers=cabecalhos, json={"themes": []},
    ).status_code == 403
    # Aluno comum ele pode editar.
    assert client.patch(
        f"/api/admin/users/{app.config['TEST_STUDENT_ID']}",
        headers=cabecalhos, json={"nome": "Aluna Nova"},
    ).status_code == 200


def test_owner_nao_muda_de_cargo(client, app):
    resposta = _dar_cargo(client, app, app.config["TEST_ADMIN_ID"], "aluno")
    assert resposta.status_code == 409


def test_owner_email_vem_de_owner_emails(client, app, monkeypatch):
    felps = _nova_conta(app, "Felps", "felps@example.com")
    monkeypatch.setenv("OWNER_EMAILS", "admin@example.com, FELPS@example.com")
    painel = client.get("/api/admin/dashboard", headers=_auth(app, felps))
    assert painel.status_code == 200
    assert painel.get_json()["access"]["owner"] is True
    assert client.get("/api/admin/cargos", headers=_auth(app, felps)).status_code == 200


def test_editar_e_excluir_cargo(client, app):
    cargo_id = _criar_cargo(client, app, "Equipe", ["visao_geral"])
    aluna = app.config["TEST_STUDENT_ID"]
    _dar_cargo(client, app, aluna, cargo_id)

    assert client.post(
        "/api/admin/cargos", headers=_owner(app), json={"nome": "equipe", "permissoes": []},
    ).status_code == 409
    assert client.post(
        "/api/admin/cargos", headers=_owner(app), json={"nome": "Z", "permissoes": ["nada"]},
    ).status_code == 400

    editado = client.patch(
        f"/api/admin/cargos/{cargo_id}", headers=_owner(app),
        json={"permissoes": ["excluidas", "visao_geral"]},
    )
    assert editado.get_json()["cargo"]["permissoes"] == ["visao_geral", "excluidas"]

    apagado = client.delete(f"/api/admin/cargos/{cargo_id}", headers=_owner(app))
    assert apagado.get_json()["membros_afetados"] == 1
    assert client.get(
        "/api/admin/dashboard", headers=_auth(app, aluna),
    ).status_code == 403


def test_so_owner_usa_email_de_owner_ainda_sem_conta(client, app, monkeypatch):
    # O email de um owner que ainda não se cadastrou não pode ir para outra conta
    # pelas mãos de um cargo: a conta viraria owner.
    monkeypatch.setenv("OWNER_EMAILS", "admin@example.com, novo-owner@example.com")
    cargo_id = _criar_cargo(client, app, "Secretaria", ["alunos", "nova_conta"])
    secretaria = _nova_conta(app, "Secretaria", "secretaria@example.com")
    _dar_cargo(client, app, secretaria, cargo_id)
    cabecalhos = _auth(app, secretaria)
    aluna = app.config["TEST_STUDENT_ID"]

    resposta = client.patch(
        f"/api/admin/users/{aluna}", headers=cabecalhos,
        json={"email": "Novo-Owner@example.com"},
    )
    assert resposta.status_code == 403
    assert client.post("/api/admin/users", headers=cabecalhos, json={
        "nome": "Falso", "email": "novo-owner@example.com", "senha": "senha-forte-123",
    }).status_code == 403
    # O owner pode.
    assert client.patch(
        f"/api/admin/users/{aluna}", headers=_owner(app),
        json={"email": "novo-owner@example.com"},
    ).status_code == 200
