"""Testes do botão "Apoie o projeto" (Pix)."""
import pytest

from app.pix import ErroConfig, _crc16, gerar_payload, validar_config
from test_ import app, client, smtp_mock, token_para  # noqa: F401 (fixtures)

CONFIG = {
    "ativo": True,
    "tipo_chave": "aleatoria",
    "chave": "123E4567-E12B-12D1-A456-426655440000",
    "nome_recebedor": "Fulano de Tal",
    "cidade": "Brasília",
    "valores": [10, "5,50", 10],
    "titulo": "Apoie o projeto",
    "mensagem": "Obrigado!\r\n\r\n\r\n\r\nValeu.",
    "texto_botao": "Apoiar",
    "locais": ["rodape", "inicio"],
}


def _admin(app):
    return {"Authorization": f"Bearer {token_para(app, app.config['TEST_ADMIN_ID'])}"}


def test_payload_igual_ao_exemplo_do_banco_central():
    config = {
        "chave": "123e4567-e12b-12d1-a456-426655440000",
        "nome_recebedor": "Fulano de Tal",
        "cidade": "BRASILIA",
    }
    assert gerar_payload(config) == (
        "00020126580014br.gov.bcb.pix0136123e4567-e12b-12d1-a456-426655440000"
        "5204000053039865802BR5913Fulano de Tal6008BRASILIA62070503***63041D3D"
    )


def test_payload_com_valor_tem_campo_54_e_crc_correto():
    config = validar_config(CONFIG)
    payload = gerar_payload(config, 5.5)
    assert "54045.50" in payload
    assert payload[-4:] == _crc16(payload[:-4])


def test_validacao_normaliza_campos():
    config = validar_config(CONFIG)
    assert config["chave"] == "123e4567-e12b-12d1-a456-426655440000"
    assert config["cidade"] == "Brasilia"
    assert config["valores"] == [5.5, 10.0]
    assert config["mensagem"] == "Obrigado!\n\nValeu."
    assert config["locais"] == ["inicio", "rodape"]


@pytest.mark.parametrize("tipo,chave,esperado", [
    ("cpf", "529.982.247-25", "52998224725"),
    ("cnpj", "11.222.333/0001-81", "11222333000181"),
    ("email", " Pix@Example.com ", "pix@example.com"),
    ("telefone", "(11) 91234-5678", "+5511912345678"),
    ("telefone", "+55 11 91234-5678", "+5511912345678"),
])
def test_tipos_de_chave_validos(tipo, chave, esperado):
    assert validar_config({**CONFIG, "tipo_chave": tipo, "chave": chave})["chave"] == esperado


@pytest.mark.parametrize("mudanca", [
    {"tipo_chave": "cpf", "chave": "123.456.789-00"},
    {"tipo_chave": "cnpj", "chave": "11.111.111/1111-11"},
    {"tipo_chave": "email", "chave": "sem-arroba"},
    {"tipo_chave": "telefone", "chave": "1234"},
    {"tipo_chave": "aleatoria", "chave": "nao-e-uuid"},
    {"tipo_chave": "bitcoin"},
    {"ativo": "sim"},
    {"chave": ""},
    {"nome_recebedor": "😀😀"},
    {"cidade": "Uma cidade com nome grande demais"},
    {"titulo": "x" * 61},
    {"mensagem": "x" * 401},
    {"valores": [0.5]},
    {"valores": [10000]},
    {"valores": ["NaN"]},
    {"valores": [True]},
    {"valores": [1, 2, 3, 4, 5, 6, 7, 8, 9]},
    {"locais": ["popup"]},
    {"locais": []},
    {"tipo_chave": "email", "chave": "a" * 60 + "@example.com", "descricao_pix": "Apoio"},
])
def test_configuracao_invalida_e_recusada(mudanca):
    with pytest.raises(ErroConfig):
        validar_config({**CONFIG, **mudanca})


def test_desligado_aceita_config_incompleta():
    config = validar_config({"ativo": False, "chave": ""})
    assert config["ativo"] is False


def test_publico_comeca_desligado_e_sem_dados(client):
    resposta = client.get("/api/apoio")
    assert resposta.status_code == 200
    assert resposta.get_json() == {"ativo": False}


def test_admin_salva_e_publico_ve_chave_e_payloads(client, app):
    salvo = client.put("/api/admin/apoio", json=CONFIG, headers=_admin(app))
    assert salvo.status_code == 200
    assert salvo.get_json()["atualizado_em"]

    publico = client.get("/api/apoio").get_json()
    assert publico["ativo"] is True
    assert publico["chave"] == "123e4567-e12b-12d1-a456-426655440000"
    assert [opcao["valor"] for opcao in publico["opcoes"]] == [None, 5.5, 10.0]
    assert all(opcao["payload"].startswith("000201") for opcao in publico["opcoes"])

    desligado = client.put(
        "/api/admin/apoio", json={**CONFIG, "ativo": False}, headers=_admin(app)
    )
    assert desligado.status_code == 200
    assert client.get("/api/apoio").get_json() == {"ativo": False}
    # A configuração continua guardada para ligar de novo depois.
    admin = client.get("/api/admin/apoio", headers=_admin(app)).get_json()
    assert admin["config"]["chave"] == "123e4567-e12b-12d1-a456-426655440000"
    assert admin["publico"] == {"ativo": False}
    assert admin["previa"]["ativo"] is True


def test_so_admin_le_e_edita_a_configuracao(client, app):
    aluno = {"Authorization": f"Bearer {token_para(app, app.config['TEST_STUDENT_ID'])}"}
    assert client.get("/api/admin/apoio", headers=aluno).status_code == 403
    assert client.put("/api/admin/apoio", json=CONFIG, headers=aluno).status_code == 403
    assert client.put("/api/admin/apoio", json=CONFIG).status_code == 401
    assert client.get("/api/apoio").get_json() == {"ativo": False}


def test_admin_recebe_erro_claro(client, app):
    resposta = client.put(
        "/api/admin/apoio",
        json={**CONFIG, "tipo_chave": "cpf", "chave": "111.111.111-11"},
        headers=_admin(app),
    )
    assert resposta.status_code == 400
    assert resposta.get_json()["erro"] == "CPF inválido."


def test_mudar_a_chave_avisa_o_suporte_por_email(client, app, monkeypatch):
    _, servidor = smtp_mock(monkeypatch)
    client.put("/api/admin/apoio", json=CONFIG, headers=_admin(app))
    assert servidor.send_message.call_count == 1
    email = servidor.send_message.call_args.args[0]
    assert email["Subject"] == "[Simu OAB] Chave Pix alterada"
    assert "123e4567-e12b-12d1-a456-426655440000" in email.get_body(("plain",)).get_content()

    # Mudar só o texto não manda aviso.
    client.put("/api/admin/apoio", json={**CONFIG, "titulo": "Ajude"}, headers=_admin(app))
    assert servidor.send_message.call_count == 1


def test_falha_no_aviso_nao_impede_salvar(client, app, monkeypatch):
    smtp_mock(monkeypatch, error=OSError("smtp fora"))
    assert client.put("/api/admin/apoio", json=CONFIG, headers=_admin(app)).status_code == 200


def test_aceita_ate_oito_valores():
    config = validar_config({**CONFIG, "valores": [2, 5, 10, 15, 20, 30, 50, 100]})
    assert len(config["valores"]) == 8
