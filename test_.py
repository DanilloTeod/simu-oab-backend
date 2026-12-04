import json
import sqlite3
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from unittest.mock import MagicMock

import pytest
from flask_jwt_extended import create_access_token, decode_token
from itsdangerous import URLSafeTimedSerializer

from app import create_app
from app.extensions import db
from app.models import (
    CadastroPendente,
    Estudante,
    Presenca,
    RespostaRevisao,
    ResultadoSimulado,
    Sessao,
)
from app import email as email_app
from app.routes import auth
from app.sessions import iniciar_sessao


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("PERSONAL_THEME_STUDENT_IDS", "")
    monkeypatch.setenv(
        "FRONTEND_ORIGINS",
        "https://simu-oab.vercel.app,http://localhost:5173",
    )
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "test-user")
    monkeypatch.setenv("SMTP_PASSWORD", "test-password")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.setenv("MAIL_FROM", "noreply@example.com")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:5173")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
        "FRONTEND_URL": "http://localhost:5173",
    })

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = Estudante(
            nome="Admin",
            email="admin@example.com",
            is_admin=True,
        )
        admin.set_senha("senha-de-teste")
        estudante = Estudante(nome="Aluna", email="aluna@example.com")
        estudante.set_senha("senha-de-teste")
        agora = datetime.now(timezone.utc)
        admin.last_activity_at = agora
        estudante.last_activity_at = agora
        db.session.add_all([admin, estudante])
        db.session.flush()
        db.session.add(ResultadoSimulado(
            estudante_id=estudante.id,
            edicao_prova=47,
            questoes_totais=1,
            questoes_corretas=1,
            respostas_marcadas=[{
                "question_id": 1,
                "subject": "etica",
                "selected_option": "a",
                "is_correct": True,
            }],
        ))
        db.session.commit()
        app.config["TEST_ADMIN_ID"] = admin.id
        app.config["TEST_STUDENT_ID"] = estudante.id

    yield app

    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def token_para(app, estudante_id, atividade=None):
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        token = iniciar_sessao(estudante)
        if atividade is not None:
            db.session.get(Sessao, decode_token(token)["sid"]).ultima_atividade = atividade
            estudante.last_activity_at = atividade
        db.session.commit()
        return token


def token_redefinicao_para(app, estudante_id):
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        return URLSafeTimedSerializer(
            app.config["JWT_SECRET_KEY"],
            salt="password-reset",
        ).dumps({
            "estudante_id": estudante.id,
            "auth_version": estudante.auth_version,
        })


def test_chave_jwt_fraca_e_rejeitada():
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        create_app({
            "JWT_SECRET_KEY": "fraca",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        })
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        create_app({
            "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
        })


def smtp_mock(monkeypatch, error=None):
    servidor = MagicMock()
    servidor_cm = MagicMock()
    servidor_cm.__enter__.return_value = servidor
    servidor_cm.__exit__.return_value = False
    fabrica = MagicMock(return_value=servidor_cm)
    if error:
        fabrica.side_effect = error
    monkeypatch.setattr(email_app.smtplib, "SMTP", fabrica)
    return fabrica, servidor


def test_login_identifica_administrador(client):
    resposta = client.post("/api/login", json={
        "email": "admin@example.com",
        "senha": "senha-de-teste",
    })

    assert resposta.status_code == 200
    assert resposta.get_json()["is_admin"] is True
    assert resposta.get_json()["can_use_personal_theme"] is True
    with client.application.app_context():
        administrador = db.session.get(
            Estudante,
            client.application.config["TEST_ADMIN_ID"],
        )
        assert administrador.last_activity_at is not None


def test_tema_pessoal_depende_do_id_autorizado_no_backend(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    app.config["PERSONAL_THEME_STUDENT_IDS"] = frozenset({estudante_id})
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        estudante.nome = "Aluna com nome não relacionado à permissão"
        db.session.commit()

    resposta_login = client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-de-teste",
    })

    assert resposta_login.status_code == 200
    assert resposta_login.get_json()["can_use_personal_theme"] is True
    token = resposta_login.get_json()["token"]
    resposta_perfil = client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resposta_perfil.get_json()["can_use_personal_theme"] is True

    app.config["PERSONAL_THEME_STUDENT_IDS"] = frozenset()
    resposta_sem_permissao = client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resposta_sem_permissao.get_json()["can_use_personal_theme"] is False


def test_tema_pessoal_nao_e_concedido_apenas_por_nome(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    app.config["PERSONAL_THEME_STUDENT_IDS"] = frozenset()
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        estudante.nome = "Aluna autorizada somente pelo identificador"
        db.session.commit()

    resposta = client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-de-teste",
    })

    assert resposta.status_code == 200
    assert resposta.get_json()["can_use_personal_theme"] is False


def test_sessao_expira_apos_uma_hora_sem_atividade(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    token = token_para(app, estudante_id, datetime.now(timezone.utc) - timedelta(hours=1, seconds=1))

    resposta = client.get(
        "/api/simulados/historico",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 401


def test_atividade_autenticada_renova_sessao(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    token = token_para(app, estudante_id, datetime.now(timezone.utc) - timedelta(minutes=55))

    resposta = client.post(
        "/api/sessao/atividade",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 200
    assert "token" not in resposta.get_json()
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        ultima_atividade = estudante.last_activity_at
        if ultima_atividade.tzinfo is None:
            ultima_atividade = ultima_atividade.replace(tzinfo=timezone.utc)
        assert datetime.now(timezone.utc) - ultima_atividade < timedelta(seconds=5)


def test_atividade_renova_jwt_proximo_da_expiracao(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    inicial = token_para(app, estudante_id)
    with app.app_context():
        claims = decode_token(inicial)
        token = create_access_token(
            identity=str(estudante_id),
            additional_claims={"auth_version": claims["auth_version"], "sid": claims["sid"]},
            expires_delta=timedelta(hours=2),
        )

    resposta = client.post(
        "/api/sessao/atividade",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["token"] != token
    with app.app_context():
        assert decode_token(resposta.get_json()["token"])["sid"] == claims["sid"]


def test_logout_revoga_toda_a_sessao_sem_afetar_outro_dispositivo(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    token = token_para(app, estudante_id)
    outro = token_para(app, estudante_id)
    with app.app_context():
        claims = decode_token(token)
        renovado = create_access_token(
            identity=str(estudante_id),
            additional_claims={"auth_version": claims["auth_version"], "sid": claims["sid"]},
        )
    original = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/sessao/sair", headers=original).status_code == 204
    assert client.post("/api/sessao/sair", headers=original).status_code == 204
    assert client.get("/api/perfil", headers={"Authorization": f"Bearer {renovado}"}).status_code == 401
    assert client.get("/api/perfil", headers={"Authorization": f"Bearer {outro}"}).status_code == 200


def test_heartbeat_de_presenca_nao_renova_sessao_inativa(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    atividade_anterior = datetime.now(timezone.utc) - timedelta(minutes=50)
    token = token_para(app, estudante_id, atividade_anterior)

    resposta = client.post(
        "/api/presenca",
        json={"session_id": "00000000-0000-0000-0000-000000000005"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 200
    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        ultima_atividade = estudante.last_activity_at
        if ultima_atividade.tzinfo is None:
            ultima_atividade = ultima_atividade.replace(tzinfo=timezone.utc)
        assert abs((ultima_atividade - atividade_anterior).total_seconds()) < 2


def test_solicitacao_redefinicao_nao_revela_se_email_existe(
    client, monkeypatch
):
    _, servidor = smtp_mock(monkeypatch)
    conhecida = client.post(
        "/api/senha/recuperar",
        json={"email": "aluna@example.com"},
    )
    desconhecida = client.post(
        "/api/senha/recuperar",
        json={"email": "nao-existe@example.com"},
    )

    assert conhecida.status_code == desconhecida.status_code == 200
    assert conhecida.get_json() == desconhecida.get_json()
    assert servidor.send_message.call_count == 1
    mensagem = servidor.send_message.call_args.args[0]
    assert mensagem["To"] == "aluna@example.com"
    url = re.search(r"http://\S+", mensagem.get_body(("plain",)).get_content()).group(0)
    parsed_url = urlparse(url)
    assert f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}" == (
        "http://localhost:5173/"
    )
    token = parse_qs(parsed_url.query)["reset_token"][0]
    assert client.post("/api/senha/redefinir", json={
        "token": token,
        "senha": "senha-nova-segura",
    }).status_code == 200


def test_falha_smtp_mantem_resposta_generica_e_registra_erro(
    client, monkeypatch, caplog
):
    smtp_mock(monkeypatch, error=OSError("smtp indisponível"))
    resposta = client.post(
        "/api/senha/recuperar",
        json={"email": "aluna@example.com"},
    )

    assert resposta.status_code == 200
    assert resposta.get_json() == {
        "mensagem": (
            "Se a conta estiver cadastrada, você receberá um email "
            "com instruções para redefinir a senha."
        )
    }
    assert "Verifique BREVO_API_KEY" in caplog.text


def test_smtp_nao_configurado_mantem_resposta_generica(
    client, monkeypatch, caplog
):
    fabrica, _ = smtp_mock(monkeypatch)
    monkeypatch.delenv("SMTP_HOST")
    resposta = client.post(
        "/api/senha/recuperar",
        json={"email": "aluna@example.com"},
    )

    assert resposta.status_code == 200
    assert resposta.get_json() == {
        "mensagem": (
            "Se a conta estiver cadastrada, você receberá um email "
            "com instruções para redefinir a senha."
        )
    }
    fabrica.assert_not_called()
    assert "Configuração de email incompleta" in caplog.text


def test_redefinicao_senha_token_valido_e_reutilizacao_rejeitada(
    client, app
):
    token = token_redefinicao_para(app, app.config["TEST_STUDENT_ID"])
    redefinida = client.post("/api/senha/redefinir", json={
        "token": token,
        "senha": "senha-nova-segura",
    })
    reutilizada = client.post("/api/senha/redefinir", json={
        "token": token,
        "senha": "outra-senha-segura",
    })

    assert redefinida.status_code == 200
    assert reutilizada.status_code == 400
    assert client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-de-teste",
    }).status_code == 401
    assert client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-nova-segura",
    }).status_code == 200


def test_redefinicao_senha_rejeita_token_expirado(
    client, app, monkeypatch
):
    token = token_redefinicao_para(app, app.config["TEST_STUDENT_ID"])
    monkeypatch.setattr(auth, "RESET_TOKEN_MAX_AGE", -1)

    resposta = client.post("/api/senha/redefinir", json={
        "token": token,
        "senha": "senha-nova-segura",
    })

    assert resposta.status_code == 400
    assert "Token inválido ou expirado" in resposta.get_json()["erro"]


def test_redefinicao_senha_exige_senha_minima(client, app):
    token = token_redefinicao_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post("/api/senha/redefinir", json={
        "token": token,
        "senha": "curta",
    })

    assert resposta.status_code == 400
    assert "8 caracteres" in resposta.get_json()["erro"]


def test_estudante_atualiza_perfil_com_senha_atual_e_revoga_token(
    client, app
):
    estudante_id = app.config["TEST_STUDENT_ID"]
    token_antigo = token_para(app, estudante_id)
    resposta = client.patch(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token_antigo}"},
        json={
            "nome": "Aluna Atualizada",
            "nova_senha": "senha-nova-segura",
            "senha_atual": "senha-de-teste",
        },
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["estudante"] == {
        "id": estudante_id,
        "nome": "Aluna Atualizada",
        "email": "aluna@example.com",
        "is_admin": False,
        "aceita_avisos": True,
    }
    assert client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token_antigo}"},
    ).status_code == 401
    token_novo = resposta.get_json()["token"]
    assert client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token_novo}"},
    ).status_code == 200
    assert client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-nova-segura",
    }).status_code == 200


def test_estudante_troca_so_o_nome_sem_senha_e_continua_logado(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    token = token_para(app, estudante_id)
    resposta = client.patch(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token}"},
        json={"nome": "  Nome Novo  "},
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["estudante"]["nome"] == "Nome Novo"
    # O token antigo continua valendo: trocar o nome não encerra sessões.
    perfil = client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert perfil.status_code == 200
    assert perfil.get_json()["nome"] == "Nome Novo"


def test_troca_de_email_depende_do_codigo_e_da_sessao_que_solicitou(client, app, monkeypatch):
    estudante_id = app.config["TEST_STUDENT_ID"]
    primeira = {"Authorization": f"Bearer {token_para(app, estudante_id)}"}
    segunda = {"Authorization": f"Bearer {token_para(app, estudante_id)}"}
    enviar = MagicMock()
    monkeypatch.setattr(auth, "enviar_email", enviar)
    nova_caixa = "aluna.nova@example.com"
    resposta = client.post("/api/perfil/email", headers=primeira, json={
        "email": nova_caixa, "senha_atual": "senha-de-teste",
    })
    assert resposta.status_code == 202
    assert client.get("/api/perfil", headers=primeira).get_json()["email"] == "aluna@example.com"
    assert enviar.call_args.args[0] == nova_caixa
    codigo = re.search(r"\b[0-9]{6}\b", enviar.call_args.args[2]).group()
    assert client.post("/api/perfil/email/confirmar", headers=segunda, json={"codigo": codigo}).status_code == 400

    confirmacao = client.post("/api/perfil/email/confirmar", headers=primeira, json={"codigo": codigo})
    assert confirmacao.status_code == 200
    novo_token = confirmacao.get_json()["token"]
    novas = {"Authorization": f"Bearer {novo_token}"}
    assert client.get("/api/perfil", headers=primeira).status_code == 401
    assert client.get("/api/perfil", headers=segunda).status_code == 401
    assert client.get("/api/perfil", headers=novas).get_json()["email"] == nova_caixa
    assert client.post("/api/perfil/email/confirmar", headers=novas, json={"codigo": codigo}).status_code == 400


def test_troca_de_email_recusa_enderecos_reservados(client, app, monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", "admin@example.com,owner-reservado@example.com")
    enviar = MagicMock()
    monkeypatch.setattr(auth, "enviar_email", enviar)
    headers = {"Authorization": f"Bearer {token_para(app, app.config['TEST_STUDENT_ID'])}"}
    resposta = client.post("/api/perfil/email", headers=headers, json={
        "email": "OWNER-RESERVADO@example.com", "senha_atual": "senha-de-teste",
    })
    assert resposta.status_code == 403
    enviar.assert_not_called()


def test_novo_vinculo_google_exige_provedor_autoritativo(client, app, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "teste.apps.googleusercontent.com")
    claims = {"sub": "conta-google-de-teste", "email": "aluna@example.com", "email_verified": True}
    monkeypatch.setattr(auth, "_verificar_token_google", lambda *_: claims)
    dados = {"credential": "identidade-de-teste"}
    assert client.post("/api/login/google", json=dados).status_code == 403
    with app.app_context():
        assert db.session.get(Estudante, app.config["TEST_STUDENT_ID"]).google_sub is None
    claims["hd"] = "example.com"
    assert client.post("/api/login/google", json=dados).status_code == 200


@pytest.mark.parametrize(
    ("dados", "status"),
    [
        ({"email": "nova@example.com"}, 400),
        ({"nova_senha": "senha-nova-segura"}, 400),
        ({"nome": "   "}, 400),
        ({"nome": "Nova", "senha_atual": "incorreta"}, 401),
        ({"email": "invalido", "senha_atual": "senha-de-teste"}, 400),
        (
            {"email": "admin@example.com", "senha_atual": "senha-de-teste"},
            400,
        ),
        (
            {
                "nova_senha": "curta",
                "senha_atual": "senha-de-teste",
            },
            400,
        ),
    ],
)
def test_edicao_perfil_rejeita_credencial_ou_dados_invalidos(
    client, app, dados, status
):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.patch(
        "/api/perfil",
        headers={"Authorization": f"Bearer {token}"},
        json=dados,
    )

    assert resposta.status_code == status


def test_historico_requer_login_e_retorna_apenas_resultados_do_aluno(client, app):
    sem_token = client.get("/api/simulados/historico")
    assert sem_token.status_code == 401

    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.get(
        "/api/simulados/historico",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 200
    assert len(resposta.get_json()) == 1
    assert resposta.get_json()[0]["edition"] == 47
    assert resposta.headers["X-Total-Count"] == "1"
    assert resposta.headers["X-Page"] == "1"
    assert resposta.headers["X-Per-Page"] == "20"
    assert resposta.headers["X-Total-Pages"] == "1"


def test_historico_pagina_resultados_e_valida_parametros(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.add_all([
            ResultadoSimulado(
                estudante_id=estudante_id,
                edicao_prova=46,
                questoes_totais=1,
                questoes_corretas=0,
                respostas_marcadas=[],
            ),
            ResultadoSimulado(
                estudante_id=estudante_id,
                edicao_prova=45,
                questoes_totais=1,
                questoes_corretas=1,
                respostas_marcadas=[],
            ),
        ])
        db.session.commit()

    token = token_para(app, estudante_id)
    pagina_um = client.get(
        "/api/simulados/historico?page=1&per_page=2",
        headers={"Authorization": f"Bearer {token}"},
    )
    pagina_dois = client.get(
        "/api/simulados/historico?page=2&per_page=2",
        headers={"Authorization": f"Bearer {token}"},
    )
    invalida = client.get(
        "/api/simulados/historico?page=1&per_page=101",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert pagina_um.status_code == 200
    assert len(pagina_um.get_json()) == 2
    assert pagina_um.headers["X-Total-Count"] == "3"
    assert pagina_um.headers["X-Total-Pages"] == "2"
    assert pagina_dois.status_code == 200
    assert len(pagina_dois.get_json()) == 1
    assert pagina_dois.get_json()[0]["edition"] not in {
        item["edition"] for item in pagina_um.get_json()
    }
    assert invalida.status_code == 400


def test_login_tem_rate_limit_por_ip(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "")
    rate_app = create_app({
        "TESTING": True,
        "RATELIMIT_ENABLED": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
    })
    with rate_app.test_client() as rate_client:
        respostas = [
            rate_client.post("/api/login", json={
                "email": f"nao-existe-{indice}@example.com",
                "senha": "senha-incorreta",
            })
            for indice in range(11)
        ]

    with rate_app.app_context():
        db.session.remove()
        db.drop_all()

    assert all(resposta.status_code == 401 for resposta in respostas[:10])
    assert respostas[-1].status_code == 429
    assert "Muitas tentativas" in respostas[-1].get_json()["erro"]
    assert "Retry-After" in respostas[-1].headers


def test_dashboard_admin_autorizado_e_rejeita_aluno_comum(client, app):
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    estudante_token = token_para(app, app.config["TEST_STUDENT_ID"])

    dashboard = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert dashboard.status_code == 200
    assert dashboard.get_json()["summary"]["total_students"] == 2
    assert dashboard.get_json()["summary"]["total_simulations"] == 1

    proibido = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {estudante_token}"},
    )
    assert proibido.status_code == 403


def test_admin_cria_conta_e_atualiza_permissao(client, app):
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    cabecalhos = {"Authorization": f"Bearer {admin_token}"}

    criada = client.post(
        "/api/admin/users",
        headers=cabecalhos,
        json={
            "nome": "Nova pessoa",
            "email": "nova@example.com",
            "senha": "senha-segura",
            "is_admin": False,
        },
    )
    assert criada.status_code == 201
    estudante_id = criada.get_json()["user"]["id"]

    promovida = client.patch(
        f"/api/admin/users/{estudante_id}/role",
        headers=cabecalhos,
        json={"is_admin": True},
    )
    assert promovida.status_code == 200

    login = client.post("/api/login", json={
        "email": "nova@example.com",
        "senha": "senha-segura",
    })
    assert login.status_code == 200
    assert login.get_json()["is_admin"] is True


def test_admin_nao_pode_remover_ultimo_administrador(
    client, app, monkeypatch
):
    monkeypatch.setenv("ADMIN_EMAILS", "")
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    resposta = client.patch(
        f"/api/admin/users/{app.config['TEST_ADMIN_ID']}/role",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"is_admin": False},
    )
    assert resposta.status_code == 409


def test_admin_edita_conta_e_redefine_senha(client, app):
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    estudante_id = app.config["TEST_STUDENT_ID"]
    resposta = client.patch(
        f"/api/admin/users/{estudante_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "nome": "Aluna Atualizada",
            "email": "atualizada@example.com",
            "senha": "nova-senha-segura",
        },
    )
    assert resposta.status_code == 200

    senha_antiga = client.post("/api/login", json={
        "email": "atualizada@example.com",
        "senha": "senha-de-teste",
    })
    senha_nova = client.post("/api/login", json={
        "email": "atualizada@example.com",
        "senha": "nova-senha-segura",
    })
    assert senha_antiga.status_code == 401
    assert senha_nova.status_code == 200


def test_exclusao_anonimiza_conta_preserva_simulados_e_revoga_token(
    client, app
):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    estudante_token = token_para(app, estudante_id)
    with app.app_context():
        db.session.add(Presenca(
            session_id="00000000-0000-0000-0000-000000000005",
            estudante_id=estudante_id,
        ))
        db.session.commit()

    resposta = client.delete(
        f"/api/admin/users/{estudante_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resposta.status_code == 200

    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        assert estudante.is_deleted is True
        assert estudante.nome == f"userdeleted{estudante_id}"
        assert estudante.email.endswith("@invalid.invalid")
        assert ResultadoSimulado.query.filter_by(
            estudante_id=estudante_id
        ).count() == 1
        presenca = db.session.get(
            Presenca, "00000000-0000-0000-0000-000000000005"
        )
        assert presenca.estudante_id is None

    historico = client.get(
        "/api/simulados/historico",
        headers={"Authorization": f"Bearer {estudante_token}"},
    )
    assert historico.status_code == 401

    painel = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert painel.status_code == 200
    assert painel.get_json()["summary"]["total_students"] == 1
    assert painel.get_json()["summary"]["total_simulations"] == 1
    excluidas = painel.get_json()["deleted_students"]
    assert [conta["name"] for conta in excluidas] == [
        f"userdeleted{estudante_id}"
    ]
    assert len(excluidas[0]["simulations"]) == 1
    assert "email" not in excluidas[0]
    assert "original_name" not in excluidas[0]
    assert "original_email" not in excluidas[0]

    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        assert estudante.nome_original is None
        assert estudante.email_original is None


def test_exclusao_com_simulados_apaga_simulados_e_revisoes(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    with app.app_context():
        db.session.add(RespostaRevisao(
            estudante_id=estudante_id,
            edicao_prova=47,
            question_id=1,
            materia="etica",
            alternativa_marcada="a",
            acertou=False,
        ))
        db.session.commit()

    resposta = client.delete(
        f"/api/admin/users/{estudante_id}?simulados=apagar",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resposta.status_code == 200
    assert resposta.get_json()["simulados"] == "apagar"

    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        assert estudante.is_deleted is True
        assert ResultadoSimulado.query.filter_by(
            estudante_id=estudante_id
        ).count() == 0
        assert RespostaRevisao.query.filter_by(
            estudante_id=estudante_id
        ).count() == 0

    painel = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).get_json()
    assert painel["summary"]["total_simulations"] == 0
    assert painel["deleted_students"] == [{
        "id": estudante_id,
        "name": f"userdeleted{estudante_id}",
        "simulations": [],
    }]


def test_admin_apaga_historico_e_mantem_conta(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    with app.app_context():
        db.session.add(RespostaRevisao(
            estudante_id=estudante_id,
            edicao_prova=47,
            question_id=1,
            materia="etica",
            alternativa_marcada="a",
            acertou=False,
        ))
        db.session.commit()

    resposta = client.delete(
        f"/api/admin/users/{estudante_id}/history",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resposta.status_code == 200
    corpo = resposta.get_json()
    assert corpo["simulados_apagados"] == 1
    assert corpo["revisoes_apagadas"] == 1

    with app.app_context():
        estudante = db.session.get(Estudante, estudante_id)
        assert estudante.is_deleted is False
        assert estudante.nome == "Aluna"
        assert ResultadoSimulado.query.filter_by(
            estudante_id=estudante_id
        ).count() == 0
        assert RespostaRevisao.query.filter_by(
            estudante_id=estudante_id
        ).count() == 0

    painel = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).get_json()
    assert painel["summary"]["total_simulations"] == 0
    # A conta continua funcionando normalmente.
    login = client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-de-teste",
    })
    assert login.status_code == 200


def test_historico_so_pode_ser_apagado_por_admin(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    aluna_token = token_para(app, estudante_id)

    resposta = client.delete(
        f"/api/admin/users/{estudante_id}/history",
        headers={"Authorization": f"Bearer {aluna_token}"},
    )
    assert resposta.status_code == 403
    with app.app_context():
        assert ResultadoSimulado.query.filter_by(
            estudante_id=estudante_id
        ).count() == 1


def test_apagar_historico_de_conta_inexistente(client, app):
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])
    resposta = client.delete(
        "/api/admin/users/9999/history",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resposta.status_code == 404


def test_exclusao_recusa_destino_de_simulados_invalido(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin_token = token_para(app, app.config["TEST_ADMIN_ID"])

    resposta = client.delete(
        f"/api/admin/users/{estudante_id}?simulados=talvez",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resposta.status_code == 400
    with app.app_context():
        assert db.session.get(Estudante, estudante_id).is_deleted is False


def test_dashboard_lista_identidade_das_contas_online(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.add(Presenca(
            session_id="00000000-0000-0000-0000-000000000006",
            estudante_id=estudante_id,
        ))
        db.session.commit()

    token = token_para(app, app.config["TEST_ADMIN_ID"])
    resposta = client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {token}"},
    )

    online = resposta.get_json()["online_users"]
    assert resposta.status_code == 200
    assert len(online) == 1
    assert online[0]["email"] == "aluna@example.com"
    assert online[0]["name"] == "Aluna"
    assert online[0]["last_activity"].endswith("+00:00")
    estudante = next(
        item for item in resposta.get_json()["students"]
        if item["email"] == "aluna@example.com"
    )
    assert estudante["last_access"].endswith("+00:00")
    assert estudante["simulations"][0]["submitted_at"].endswith("+00:00")


def test_presenca_conta_estudantes_e_sessoes_anonimas(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    with app.app_context():
        db.session.add_all([
            Presenca(
                session_id="00000000-0000-0000-0000-000000000001",
                estudante_id=estudante_id,
            ),
            Presenca(
                session_id="00000000-0000-0000-0000-000000000002",
                estudante_id=estudante_id,
            ),
            Presenca(
                session_id="00000000-0000-0000-0000-000000000004",
            ),
        ])
        db.session.commit()

    token = token_para(app, estudante_id)
    resposta = client.post(
        "/api/presenca",
        json={"session_id": "00000000-0000-0000-0000-000000000003"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["online_students"] == 1
    assert resposta.get_json()["online_anonymous"] == 1
    assert resposta.get_json()["online_total"] == 2


def test_presenca_janela_online_de_cinco_minutos(client, app):
    agora = datetime.now(timezone.utc)
    with app.app_context():
        db.session.add_all([
            Presenca(
                session_id="00000000-0000-0000-0000-000000000011",
                ultima_atividade=agora - timedelta(minutes=4),
            ),
            Presenca(
                session_id="00000000-0000-0000-0000-000000000012",
                ultima_atividade=agora - timedelta(minutes=6),
            ),
        ])
        db.session.commit()

    resposta = client.post(
        "/api/presenca",
        json={"session_id": "00000000-0000-0000-0000-000000000013"},
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["online_anonymous"] == 2


def test_presenca_limpa_registros_antigos_de_vez_em_quando(client, app):
    from app.routes import admin as admin_routes

    admin_routes._ultima_limpeza_presenca = None
    antiga = "00000000-0000-0000-0000-000000000021"
    with app.app_context():
        db.session.add(Presenca(
            session_id=antiga,
            ultima_atividade=datetime.now(timezone.utc) - timedelta(days=2),
        ))
        db.session.commit()

    client.post(
        "/api/presenca",
        json={"session_id": "00000000-0000-0000-0000-000000000022"},
    )
    with app.app_context():
        assert db.session.get(Presenca, antiga) is None
        db.session.add(Presenca(
            session_id=antiga,
            ultima_atividade=datetime.now(timezone.utc) - timedelta(days=2),
        ))
        db.session.commit()

    # Logo em seguida a limpeza não roda de novo (economiza escrita).
    client.post(
        "/api/presenca",
        json={"session_id": "00000000-0000-0000-0000-000000000022"},
    )
    with app.app_context():
        assert db.session.get(Presenca, antiga) is not None


def test_salvar_simulado_persiste_resultado(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        json={
            "edition": 45,
            "total_questions": 1,
            "score": 0,
            "answers": [{
                "question_id": 2,
                "subject": "civil",
                "selected_option": "b",
                "is_correct": False,
            }],
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 201
    assert resposta.get_json()["resultado_id"]


def test_cors_permite_preflight_da_vercel(client):
    resposta = client.options(
        "/api/presenca",
        headers={
            "Origin": "https://simu-oab.vercel.app",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert resposta.headers["Access-Control-Allow-Origin"] == (
        "https://simu-oab.vercel.app"
    )
    assert "POST" in resposta.headers["Access-Control-Allow-Methods"]
    assert "X-Total-Count" in resposta.headers["Access-Control-Expose-Headers"]


def test_respostas_da_api_incluem_headers_de_seguranca(client):
    resposta = client.get("/api/presenca")

    assert resposta.headers["X-Content-Type-Options"] == "nosniff"
    assert resposta.headers["X-Frame-Options"] == "DENY"
    assert resposta.headers["Referrer-Policy"] == (
        "strict-origin-when-cross-origin"
    )
    assert resposta.headers["Content-Security-Policy"] == (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    )


def test_migracao_adiciona_colunas_em_banco_existente(tmp_path, monkeypatch):
    database_path = tmp_path / "banco_antigo.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute("""
            CREATE TABLE estudante (
                id INTEGER PRIMARY KEY,
                nome VARCHAR(120) NOT NULL,
                email VARCHAR(150) UNIQUE NOT NULL,
                senha_hash VARCHAR(255) NOT NULL
            )
        """)
        connection.execute(
            "INSERT INTO estudante (nome, email, senha_hash) "
            "VALUES (?, ?, ?)",
            ("Admin legado", "admin-legado@example.com", "hash"),
        )

    monkeypatch.setenv("ADMIN_EMAILS", "admin-legado@example.com")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
    })
    with app.app_context():
        estudante = db.session.get(Estudante, 1)
        assert estudante.is_admin is True
        assert estudante.is_deleted is False
        assert estudante.auth_version == 0
        assert estudante.last_activity_at is None


def _payload_simulado(**mudancas):
    payload = {
        "edition": 45,
        "total_questions": 2,
        "score": 1,
        "answers": [
            {"question_id": 1, "subject": "civil",
             "selected_option": "a", "is_correct": True},
            {"question_id": 30, "subject": "penal",
             "selected_option": "c", "is_correct": False},
        ],
    }
    payload.update(mudancas)
    return payload


@pytest.mark.parametrize("mudancas", [
    {"total_questions": 0},
    {"total_questions": 1000},
    {"edition": "abc"},
    {"edition": 0},
    {"answers": "texto"},
    {"answers": [{"question_id": 1}]},
    {"edition": 38},  # edição sem gabarito no servidor
    {"answers": [{"question_id": 81, "selected_option": "a"}]},
    {"answers": [{"question_id": 1, "selected_option": "a"}] * 2},
    {"answers": [{"question_id": 1, "subject": "civil",
                  "selected_option": "z", "is_correct": True}] * 2},
])
def test_salvar_simulado_rejeita_payload_invalido(client, app, mudancas):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        json=_payload_simulado(**mudancas),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 400
    assert "detalhes" not in resposta.get_json()


def test_salvar_simulado_rejeita_corpo_gigante(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        data="x" * (300 * 1024),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 413


def test_estatisticas_agregam_por_materia_e_evolucao(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post(
        "/api/simulados/salvar", json=_payload_simulado(), headers=headers,
    ).status_code == 201

    resposta = client.get("/api/estatisticas", headers=headers)
    dados = resposta.get_json()

    assert resposta.status_code == 200
    # 1 simulado do fixture (1 questão certa) + 1 novo (1 de 2)
    assert dados["completed_simulations"] == 2
    assert dados["questions_answered"] == 3
    assert dados["correct_answers"] == 2
    assert dados["overall_accuracy"] == 66.7
    materias = {item["subject"]: item for item in dados["subjects"]}
    assert materias["etica"]["accuracy"] == 100
    assert materias["administrativo"]["accuracy"] == 0
    assert "penal" not in materias  # matéria vem do gabarito, não do cliente
    assert len(dados["evolution"]) == 2
    assert dados["evolution"][-1]["percentage"] == 50


def test_estatisticas_exigem_autenticacao_e_isolam_alunos(client, app):
    assert client.get("/api/estatisticas").status_code == 401

    token = token_para(app, app.config["TEST_ADMIN_ID"])
    dados = client.get(
        "/api/estatisticas", headers={"Authorization": f"Bearer {token}"},
    ).get_json()
    assert dados["completed_simulations"] == 0
    assert dados["overall_accuracy"] == 0


def test_cadastro_rejeita_email_invalido_e_senha_comum(client, emails_enviados):
    base = {"nome": "Ana", "email": "ana@example.com", "senha": "senha-forte-1"}
    assert client.post(
        "/api/cadastro", json={**base, "email": "sem-arroba"},
    ).status_code == 400
    assert client.post(
        "/api/cadastro", json={**base, "senha": "12345678"},
    ).status_code == 400
    assert client.post("/api/cadastro", json=base).status_code == 202


def test_login_tem_rate_limit_por_email(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "")
    rate_app = create_app({
        "TESTING": True,
        "RATELIMIT_ENABLED": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
    })
    with rate_app.test_client() as rate_client:
        respostas = [
            rate_client.post("/api/login", json={
                "email": "alvo@example.com", "senha": "errada",
            })
            for _ in range(9)
        ]
    with rate_app.app_context():
        db.session.remove()
        db.drop_all()

    assert all(r.status_code == 401 for r in respostas[:8])
    assert respostas[-1].status_code == 429


def _salvar(client, headers, **mudancas):
    resposta = client.post(
        "/api/simulados/salvar",
        json=_payload_simulado(**mudancas),
        headers=headers,
    )
    assert resposta.status_code == 201


def _revisar(client, headers, *respostas):
    return client.post("/api/revisao/salvar", headers=headers, json={
        "answers": [
            {"edition": edicao, "question_id": qid, "selected_option": opcao}
            for edicao, qid, opcao in respostas
        ],
    })


def test_revisao_lista_questoes_erradas_priorizando_materia_fraca(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    headers = {"Authorization": f"Bearer {token}"}
    # Ed. 45: acerta Q1 (ética) e erra Q30 (administrativo, gabarito "b").
    _salvar(client, headers)
    # Ed. 46: erra Q1 (ética, gabarito "c") e acerta Q31 (administrativo).
    _salvar(client, headers, edition=46, answers=[
        {"question_id": 1, "selected_option": "a"},
        {"question_id": 31, "selected_option": "a"},
    ])
    # Erra de novo a Q30 da 45: administrativo fica com 1/3 e ética com 2/3.
    _salvar(client, headers, total_questions=1, answers=[
        {"question_id": 30, "selected_option": "c"},
    ])

    resposta = client.get("/api/revisao/erros", headers=headers)
    dados = resposta.get_json()

    assert resposta.status_code == 200
    assert dados["total_pending"] == 2
    assert [(q["edition"], q["question_id"]) for q in dados["questions"]] == [
        (45, 30), (46, 1),
    ]
    primeira = dados["questions"][0]
    assert primeira["subject"] == "administrativo"
    assert primeira["times_wrong"] == 2
    assert primeira["last_selected_option"] == "c"
    assert primeira["last_wrong_at"]
    assert [m["subject"] for m in dados["subjects"]] == ["administrativo", "etica"]
    assert dados["subjects"][0]["pending"] == 1


def test_salvar_simulado_com_varias_edicoes(client, app):
    """Treino por matéria: edition 0 e cada resposta com a sua edição."""
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    headers = {"Authorization": f"Bearer {token}"}
    # Erra a Q30 da 45 (gabarito "b") e acerta a Q1 da 46 (gabarito "c").
    _salvar(client, headers, edition=0, total_questions=3, answers=[
        {"edition": 45, "question_id": 30, "selected_option": "c"},
        {"edition": "46", "question_id": 1, "selected_option": "c"},
    ])

    historico = client.get("/api/simulados/historico", headers=headers).get_json()
    assert historico[0]["edition"] == 0
    assert historico[0]["score"] == 1
    assert historico[0]["total_questions"] == 3
    assert [(r["edition"], r["question_id"]) for r in historico[0]["answers"]] == [
        (45, 30), (46, 1),
    ]

    erros = client.get("/api/revisao/erros", headers=headers).get_json()
    assert [(q["edition"], q["question_id"]) for q in erros["questions"]] == [(45, 30)]


@pytest.mark.parametrize("mudancas", [
    # resposta sem a própria edição
    {"edition": 0, "answers": [{"question_id": 1, "selected_option": "a"}]},
    # edição sem gabarito no servidor
    {"edition": 0, "answers": [{"edition": 38, "question_id": 1, "selected_option": "a"}]},
    # mesma questão da mesma edição duas vezes
    {"edition": 0, "answers": [{"edition": 45, "question_id": 1, "selected_option": "a"}] * 2},
    # acima do limite de 80 questões
    {"edition": 0, "total_questions": 81, "answers": []},
])
def test_salvar_simulado_com_varias_edicoes_rejeita_payload_invalido(client, app, mudancas):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        json=_payload_simulado(**mudancas),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 400


def test_acertar_na_revisao_tira_questao_da_fila(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    headers = {"Authorization": f"Bearer {token}"}
    _salvar(client, headers)

    resposta = _revisar(client, headers, (45, 30, "B"))
    assert resposta.status_code == 201
    assert resposta.get_json()["correct"] == 1

    dados = client.get("/api/revisao/erros", headers=headers).get_json()
    assert dados["total_pending"] == 0
    assert dados["questions"] == []

    # A revisão não conta como simulado concluído.
    estatisticas = client.get("/api/estatisticas", headers=headers).get_json()
    assert estatisticas["completed_simulations"] == 2

    # Errar de novo na revisão devolve a questão para a fila.
    _revisar(client, headers, (45, 30, "a"))
    dados = client.get("/api/revisao/erros", headers=headers).get_json()
    assert dados["total_pending"] == 1
    assert dados["questions"][0]["times_wrong"] == 2


def test_revisao_corrige_com_gabarito_do_servidor(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    headers = {"Authorization": f"Bearer {token}"}
    resposta = client.post("/api/revisao/salvar", headers=headers, json={
        "answers": [{"edition": 45, "question_id": 30, "subject": "penal",
                     "selected_option": "a", "is_correct": True}],
    })
    assert resposta.status_code == 201
    assert resposta.get_json()["correct"] == 0
    with app.app_context():
        salva = RespostaRevisao.query.one()
        assert salva.acertou is False
        assert salva.materia == "administrativo"


@pytest.mark.parametrize("payload", [
    None,
    {},
    {"answers": []},
    {"answers": "texto"},
    {"answers": [{"question_id": 2, "selected_option": "a"}]},
    {"answers": [{"edition": 0, "question_id": 2, "selected_option": "a"}]},
    {"answers": [{"edition": 30, "question_id": 2, "selected_option": "a"}]},
    {"answers": [{"edition": 45, "question_id": 81, "selected_option": "a"}]},
    {"answers": [{"edition": 45, "question_id": 2, "selected_option": "z"}]},
    {"answers": [{"edition": 45, "question_id": 2, "selected_option": "a"}] * 2},
])
def test_salvar_revisao_rejeita_payload_invalido(client, app, payload):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/revisao/salvar",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resposta.status_code == 400


def test_revisao_exige_login_e_isola_alunos(client, app):
    assert client.get("/api/revisao/erros").status_code == 401
    assert client.post("/api/revisao/salvar", json={}).status_code == 401

    aluna = {"Authorization": f"Bearer {token_para(app, app.config['TEST_STUDENT_ID'])}"}
    _salvar(client, aluna)

    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}
    dados = client.get("/api/revisao/erros", headers=admin).get_json()
    assert dados["total_pending"] == 0


def test_salvar_simulado_corrige_com_gabarito_do_servidor(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    # Cliente tenta forjar: diz que acertou tudo, mas Q30 é "b" e Q40 é "a".
    resposta = client.post(
        "/api/simulados/salvar",
        json={
            "edition": 45,
            "total_questions": 3,
            "score": 3,
            "answers": [
                {"question_id": 1, "subject": "civil",
                 "selected_option": "A", "is_correct": True},
                {"question_id": 30, "subject": "civil",
                 "selected_option": "c", "is_correct": True},
                {"question_id": 40, "subject": "civil",
                 "selected_option": "c", "is_correct": True},
            ],
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 201
    dados = resposta.get_json()
    assert dados["score"] == 1
    assert [r["is_correct"] for r in dados["answers"]] == [True, False, False]
    assert [r["subject"] for r in dados["answers"]] == [
        "etica", "administrativo", "civil",
    ]
    with app.app_context():
        salvo = db.session.get(ResultadoSimulado, dados["resultado_id"])
        assert salvo.questoes_corretas == 1
        assert salvo.respostas_marcadas == dados["answers"]


def test_salvar_simulado_aceita_payload_sem_score_e_is_correct(client, app):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        json={
            "edition": "45",
            "total_questions": 80,
            "answers": [{"question_id": 1, "selected_option": "a"}],
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 201
    assert resposta.get_json()["score"] == 1


@pytest.mark.parametrize("opcao", ["a", "b", "c", "d"])
def test_questao_anulada_vale_ponto_para_qualquer_alternativa(
    client, app, opcao,
):
    token = token_para(app, app.config["TEST_STUDENT_ID"])
    resposta = client.post(
        "/api/simulados/salvar",
        json={
            "edition": 40,  # questão 5 da 40ª edição foi anulada
            "total_questions": 1,
            "answers": [{"question_id": 5, "selected_option": opcao}],
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resposta.status_code == 201
    assert resposta.get_json()["score"] == 1


def test_gabarito_do_servidor_cobre_edicoes_e_anuladas():
    from app.gabaritos import carregar_gabaritos

    gabaritos = carregar_gabaritos()
    assert sorted(gabaritos) == list(range(39, 48))
    assert all(len(questoes) == 80 for questoes in gabaritos.values())
    assert gabaritos[40][5]["correta"] is None
    assert gabaritos[42][43]["correta"] is None
    assert gabaritos[47][47]["correta"] is None
    assert gabaritos[45][1] == {"correta": "a", "materia": "etica"}


def _login_aluna(client):
    return client.post("/api/login", json={
        "email": "aluna@example.com",
        "senha": "senha-de-teste",
    })


def test_aluno_comum_comeca_sem_temas_extras(client):
    resposta = _login_aluna(client)

    assert resposta.status_code == 200
    assert resposta.get_json()["extra_themes"] == []


def test_administrador_recebe_todos_os_temas_extras(client):
    resposta = client.post("/api/login", json={
        "email": "admin@example.com",
        "senha": "senha-de-teste",
    })

    assert resposta.get_json()["extra_themes"] == [
        "mist", "mist-dark", "forest", "forest-dark", "plum", "personal",
        "card-purple-black", "card-white-gray",
    ]


def test_admin_libera_temas_para_um_aluno(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}

    resposta = client.put(
        f"/api/admin/users/{estudante_id}/themes",
        headers=admin,
        json={"themes": ["plum", "forest", "plum"]},
    )
    assert resposta.status_code == 200
    assert resposta.get_json()["extra_themes"] == ["forest", "plum"]

    dashboard = client.get("/api/admin/dashboard", headers=admin).get_json()
    aluna = next(item for item in dashboard["students"] if item["id"] == estudante_id)
    assert aluna["extra_themes"] == ["forest", "plum"]

    login = _login_aluna(client).get_json()
    assert login["extra_themes"] == ["forest", "plum"]
    assert login["can_use_personal_theme"] is False
    perfil = client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {login['token']}"},
    )
    assert perfil.get_json()["extra_themes"] == ["forest", "plum"]

    client.put(
        f"/api/admin/users/{estudante_id}/themes",
        headers=admin,
        json={"themes": ["personal"]},
    )
    login = _login_aluna(client).get_json()
    assert login["extra_themes"] == ["personal"]
    assert login["can_use_personal_theme"] is True

    client.put(
        f"/api/admin/users/{estudante_id}/themes",
        headers=admin,
        json={"themes": []},
    )
    assert _login_aluna(client).get_json()["extra_themes"] == []


def test_tema_pessoal_pelo_env_aparece_nos_temas_extras(client, app):
    app.config["PERSONAL_THEME_STUDENT_IDS"] = frozenset({app.config["TEST_STUDENT_ID"]})

    assert _login_aluna(client).get_json()["extra_themes"] == ["personal"]


def test_liberar_temas_valida_entrada_e_permissao(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}
    aluna = {"Authorization": f"Bearer {token_para(app, estudante_id)}"}
    rota = f"/api/admin/users/{estudante_id}/themes"

    assert client.put(rota, headers=aluna, json={"themes": ["plum"]}).status_code == 403
    assert client.put(rota, headers=admin, json={"themes": "plum"}).status_code == 400
    assert client.put(rota, headers=admin, json={"themes": ["neon"]}).status_code == 400
    assert client.put(rota, headers=admin, json={"themes": ["ocean"]}).status_code == 400
    assert client.put(
        "/api/admin/users/9999/themes", headers=admin, json={"themes": []}
    ).status_code == 404


# Cadastro com código de confirmação por email

@pytest.fixture
def emails_enviados(monkeypatch):
    enviados = []

    def falso_enviar(destinatario, email, reply_to=None):
        enviados.append({
            "to": destinatario, "subject": email.assunto, "text": email.texto,
            "html": email.html,
        })

    monkeypatch.setattr(auth, "enviar", falso_enviar)
    return enviados


def codigo_do_email(email):
    return re.search(r"\b(\d{6})\b", email["text"]).group(1)


CADASTRO_BASE = {"nome": "Ana Souza", "email": "Ana@Example.com", "senha": "senha-forte-1"}


def test_cadastro_envia_codigo_e_so_cria_conta_ao_confirmar(
    client, emails_enviados
):
    resposta = client.post("/api/cadastro", json=CADASTRO_BASE)
    assert resposta.status_code == 202
    assert resposta.get_json()["verificacao_pendente"] is True
    assert resposta.get_json()["email"] == "ana@example.com"
    assert len(emails_enviados) == 1
    assert emails_enviados[0]["to"] == "ana@example.com"
    codigo = codigo_do_email(emails_enviados[0])
    assert codigo in emails_enviados[0]["subject"]

    # Antes de confirmar, não há conta e o login falha.
    assert client.post("/api/login", json={
        "email": "ana@example.com", "senha": "senha-forte-1",
    }).status_code == 401
    with client.application.app_context():
        assert Estudante.query.filter_by(email="ana@example.com").first() is None
        pendente = CadastroPendente.query.filter_by(email="ana@example.com").one()
        assert codigo not in pendente.codigo_hash

    confirmado = client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": f" {codigo[:3]} {codigo[3:]} ",
    })
    assert confirmado.status_code == 201
    dados = confirmado.get_json()
    assert dados["token"]
    assert dados["estudante"]["nome"] == "Ana Souza"
    perfil = client.get(
        "/api/perfil", headers={"Authorization": f"Bearer {dados['token']}"},
    )
    assert perfil.status_code == 200
    assert client.post("/api/login", json={
        "email": "ana@example.com", "senha": "senha-forte-1",
    }).status_code == 200
    with client.application.app_context():
        assert CadastroPendente.query.count() == 0

    # O código não serve duas vezes.
    assert client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": codigo,
    }).status_code == 400


def test_cadastro_com_email_existente_nao_envia_codigo(client, emails_enviados):
    resposta = client.post("/api/cadastro", json={
        **CADASTRO_BASE, "email": "aluna@example.com",
    })
    assert resposta.status_code == 409
    assert emails_enviados == []


def test_codigo_errado_conta_tentativas_e_bloqueia(client, emails_enviados):
    client.post("/api/cadastro", json=CADASTRO_BASE)
    codigo = codigo_do_email(emails_enviados[0])
    errado = "000000" if codigo != "000000" else "111111"

    for restantes in (4, 3, 2, 1):
        resposta = client.post("/api/cadastro/confirmar", json={
            "email": "ana@example.com", "codigo": errado,
        })
        assert resposta.status_code == 400
        assert str(restantes) in resposta.get_json()["erro"]
    assert client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": errado,
    }).status_code == 400
    # Depois de 5 erros, nem o código certo vale mais.
    bloqueado = client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": codigo,
    })
    assert bloqueado.status_code == 400
    assert "Peça um novo código" in bloqueado.get_json()["erro"]


def test_codigo_expirado_nao_vale(client, emails_enviados):
    client.post("/api/cadastro", json=CADASTRO_BASE)
    codigo = codigo_do_email(emails_enviados[0])
    with client.application.app_context():
        pendente = CadastroPendente.query.one()
        pendente.expira_em = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()
    assert client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": codigo,
    }).status_code == 400


def test_reenviar_codigo_respeita_intervalo_e_troca_o_codigo(
    client, emails_enviados
):
    client.post("/api/cadastro", json=CADASTRO_BASE)
    primeiro = codigo_do_email(emails_enviados[0])

    cedo = client.post("/api/cadastro/reenviar", json={"email": "ana@example.com"})
    assert cedo.status_code == 429
    assert cedo.get_json()["aguardar_segundos"] > 0
    assert len(emails_enviados) == 1

    with client.application.app_context():
        pendente = CadastroPendente.query.one()
        pendente.enviado_em = datetime.now(timezone.utc) - timedelta(minutes=2)
        db.session.commit()
    assert client.post(
        "/api/cadastro/reenviar", json={"email": "ana@example.com"},
    ).status_code == 200
    assert len(emails_enviados) == 2
    segundo = codigo_do_email(emails_enviados[1])

    if primeiro != segundo:
        assert client.post("/api/cadastro/confirmar", json={
            "email": "ana@example.com", "codigo": primeiro,
        }).status_code == 400
    assert client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": segundo,
    }).status_code == 201


def test_reenviar_sem_cadastro_pendente_tem_resposta_generica(
    client, emails_enviados
):
    resposta = client.post(
        "/api/cadastro/reenviar", json={"email": "ninguem@example.com"},
    )
    assert resposta.status_code == 200
    assert emails_enviados == []


def test_falha_no_envio_do_codigo_avisa_o_aluno(client, monkeypatch, caplog):
    def falha(*args, **kwargs):
        raise OSError("fora do ar")

    monkeypatch.setattr(auth, "enviar", falha)
    resposta = client.post("/api/cadastro", json=CADASTRO_BASE)
    assert resposta.status_code == 503
    assert "Não foi possível enviar o código" in resposta.get_json()["erro"]
    assert "BREVO_API_KEY" in caplog.text


def test_envio_pela_brevo_usa_api_http(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "chave-de-teste")
    monkeypatch.setenv("MAIL_FROM", "Simulado OAB <simulado@example.com>")
    chamadas = []

    class RespostaFalsa:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen_falso(requisicao, timeout):
        chamadas.append(requisicao)
        return RespostaFalsa()

    monkeypatch.setattr(email_app.urllib.request, "urlopen", urlopen_falso)
    fabrica_smtp = MagicMock()
    monkeypatch.setattr(email_app.smtplib, "SMTP", fabrica_smtp)

    email_app.enviar_email("ana@example.com", "Assunto", "Texto", "<p>Texto</p>")

    fabrica_smtp.assert_not_called()
    assert len(chamadas) == 1
    requisicao = chamadas[0]
    assert requisicao.full_url == "https://api.brevo.com/v3/smtp/email"
    assert requisicao.get_header("Api-key") == "chave-de-teste"
    corpo = json.loads(requisicao.data)
    assert corpo["sender"] == {"email": "simulado@example.com", "name": "Simulado OAB"}
    assert corpo["to"] == [{"email": "ana@example.com"}]
    assert corpo["htmlContent"] == "<p>Texto</p>"


def test_cadastro_envia_codigo_por_smtp_sem_brevo(client, monkeypatch):
    # Caminho do Gmail: só variáveis SMTP_*, nenhuma variável da Brevo.
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("MAIL_FROM", "Simu-OAB <simuoabsupport@gmail.com>")
    fabrica, servidor = smtp_mock(monkeypatch)

    resposta = client.post("/api/cadastro", json=CADASTRO_BASE)

    assert resposta.status_code == 202
    fabrica.assert_called_once_with("smtp.gmail.com", 587, timeout=10)
    servidor.starttls.assert_called_once()
    servidor.login.assert_called_once_with("test-user", "test-password")
    mensagem = servidor.send_message.call_args.args[0]
    assert mensagem["To"] == "ana@example.com"
    assert mensagem["From"] == "Simu-OAB <simuoabsupport@gmail.com>"
    codigo = re.search(r"\b(\d{6})\b", mensagem["Subject"]).group(1)
    assert codigo in mensagem.get_body(("plain",)).get_content()
    assert client.post("/api/cadastro/confirmar", json={
        "email": "ana@example.com", "codigo": codigo,
    }).status_code == 201


def test_admin_libera_cores_exclusivas_do_cartao(client, app):
    estudante_id = app.config["TEST_STUDENT_ID"]
    admin = {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}

    resposta = client.put(
        f"/api/admin/users/{estudante_id}/themes",
        headers=admin,
        json={"themes": ["card-white-gray", "plum"]},
    )

    assert resposta.status_code == 200
    assert resposta.get_json()["extra_themes"] == ["plum", "card-white-gray"]
    assert _login_aluna(client).get_json()["extra_themes"] == ["plum", "card-white-gray"]
