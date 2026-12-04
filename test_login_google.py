"""Testes do login com Google (POST /api/login/google).

Os tokens são assinados de verdade com uma chave gerada aqui; só a busca
das chaves públicas do Google é trocada pela nossa chave de teste.
"""
import time
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import exceptions
from google.oauth2 import id_token

from app import create_app
from app.extensions import db
from app.models import Estudante

CLIENT_ID = "123-teste.apps.googleusercontent.com"
CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _certificado(chave):
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "teste")])
    agora = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(nome).issuer_name(nome)
        .public_key(chave.public_key())
        .serial_number(1)
        .not_valid_before(agora - timedelta(days=1))
        .not_valid_after(agora + timedelta(days=1))
        .sign(chave, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


CERTS = {"kid1": _certificado(CHAVE)}


def _token(chave=CHAVE, **campos):
    agora = int(time.time())
    dados = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-123",
        "email": "nova@gmail.com",
        "email_verified": True,
        "name": "Nova Aluna",
        "iat": agora,
        "exp": agora + 300,
    }
    dados.update(campos)
    dados = {k: v for k, v in dados.items() if v is not None}
    return jwt.encode(dados, chave, algorithm="RS256", headers={"kid": "kid1"})


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("ADMIN_EMAILS", "")
    monkeypatch.setattr(id_token, "_fetch_certs", lambda *a, **k: CERTS)
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
    })
    with app.app_context():
        db.drop_all()
        db.create_all()
        antiga = Estudante(nome="Antiga", email="antiga@gmail.com")
        antiga.set_senha("senha-de-teste")
        db.session.add(antiga)
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def _entrar(client, credencial):
    return client.post("/api/login/google", json={"credential": credencial})


def test_primeiro_login_cria_conta(client, app):
    resposta = _entrar(client, _token())
    assert resposta.status_code == 200
    corpo = resposta.get_json()
    assert corpo["token"]
    assert corpo["estudante"]["nome"] == "Nova Aluna"
    with app.app_context():
        conta = Estudante.query.filter_by(email="nova@gmail.com").one()
        assert conta.google_sub == "google-123"

    # O token devolvido vale nas rotas protegidas.
    perfil = client.get(
        "/api/perfil",
        headers={"Authorization": f"Bearer {corpo['token']}"},
    )
    assert perfil.status_code == 200
    assert perfil.get_json()["email"] == "nova@gmail.com"


def test_segundo_login_reusa_a_conta(client, app):
    _entrar(client, _token())
    resposta = _entrar(client, _token(email="NOVA@gmail.com"))
    assert resposta.status_code == 200
    with app.app_context():
        assert Estudante.query.filter_by(google_sub="google-123").count() == 1


def test_liga_conta_existente_com_mesmo_email(client, app):
    resposta = _entrar(client, _token(sub="g-antiga", email="Antiga@Gmail.com"))
    assert resposta.status_code == 200
    assert resposta.get_json()["estudante"]["nome"] == "Antiga"
    with app.app_context():
        conta = Estudante.query.filter_by(email="antiga@gmail.com").one()
        assert conta.google_sub == "g-antiga"
        # A senha antiga continua funcionando.
    assert client.post("/api/login", json={
        "email": "antiga@gmail.com", "senha": "senha-de-teste",
    }).status_code == 200


def test_login_pelo_sub_mesmo_se_email_mudou(client, app):
    _entrar(client, _token())
    resposta = _entrar(client, _token(email="outro@gmail.com"))
    assert resposta.status_code == 200
    with app.app_context():
        assert Estudante.query.count() == 2


def test_email_ligado_a_outra_conta_google(client):
    _entrar(client, _token(sub="g-1", email="antiga@gmail.com"))
    resposta = _entrar(client, _token(sub="g-2", email="antiga@gmail.com"))
    assert resposta.status_code == 409


def test_email_nao_confirmado_e_recusado(client):
    assert _entrar(client, _token(email_verified=False)).status_code == 401


def test_email_externo_precisa_de_confirmacao_pelo_simu_oab(client, app):
    assert _entrar(client, _token(email="aluna@example.com")).status_code == 403
    with app.app_context():
        assert Estudante.query.filter_by(email="aluna@example.com").first() is None


def test_google_workspace_pode_criar_conta(client):
    assert _entrar(client, _token(email="aluna@example.com", hd="example.com")).status_code == 200


@pytest.mark.parametrize("campos", [
    {"aud": "outro-site.apps.googleusercontent.com"},
    {"iss": "https://evil.example.com"},
    {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
])
def test_token_invalido(client, campos):
    assert _entrar(client, _token(**campos)).status_code == 401


def test_assinatura_falsa(client):
    outra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _entrar(client, _token(chave=outra)).status_code == 401


@pytest.mark.parametrize("corpo", [None, {}, {"credential": 5}, {"credential": ""}])
def test_corpo_invalido(client, corpo):
    assert client.post("/api/login/google", json=corpo).status_code == 400


def test_conta_excluida(client, app):
    with app.app_context():
        conta = Estudante.query.filter_by(email="antiga@gmail.com").one()
        conta.is_deleted = True
        db.session.commit()
    assert _entrar(client, _token(email="antiga@gmail.com")).status_code == 403


def test_sem_client_id_configurado(client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    assert _entrar(client, _token()).status_code == 503


def test_google_fora_do_ar(client, monkeypatch):
    def falha(*args, **kwargs):
        raise exceptions.TransportError("sem rede")
    monkeypatch.setattr(id_token, "_fetch_certs", falha)
    assert _entrar(client, _token()).status_code == 503


def test_admin_por_email(client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "nova@gmail.com")
    assert _entrar(client, _token()).get_json()["is_admin"] is True
