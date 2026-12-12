import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest
from sqlalchemy import URL, inspect

from app import create_app
from app.extensions import db
from app.gabaritos import carregar_gabaritos
from app.models import Estudante, ResultadoSimulado, SessaoInedita
from app.routes import ineditas
from app.routes.admin import apagar_historico
from scripts import recorrigir_simulados
from scripts.migrar_ineditas import executar

BASE = "/api/ineditas"
SENHA = "uma-senha-sintetica-do-teste"


def questao(numero, materia, nivel, correta="a"):
    return {
        "id": f"AUT-SINTETICA-{numero}",
        "tipo": "autoral",
        "disciplina": materia,
        "dificuldade": nivel,
        "estado_revisao": "AGUARDANDO_REVISAO_INDEPENDENTE",
        "data_referencia_juridica": "2026-12-12",
        "enunciado": f"Enunciado de teste {numero}",
        "alternativas": {letra: f"Alternativa {letra}" for letra in "abcd"},
        "correta": correta,
        "autor": {"modelo": "MARCADOR_INTERNO"},
        "gabarito": {
            "resumo": "Resumo privativo",
            "explicacao": "Comentário de teste",
            "alternativas": {letra: f"Fundamentação {letra}" for letra in "abcd"},
            "interno": "MARCADOR_INTERNO",
        },
        "referencias": [{
            "source_id": "teste",
            "localizador": "Seção sintética",
            "trecho": "Citação de teste",
            "url": "https://example.test",
            "interno": "MARCADOR_INTERNO",
        }],
    }


@pytest.fixture
def app(tmp_path):
    catalogo = tmp_path / "autorais.json"
    catalogo.write_text(json.dumps({
        "version": 1,
        "questions": [
            questao(1, "etica", "facil"),
            questao(2, "etica", "media", "b"),
            questao(3, "civil", "facil", "c"),
        ],
    }), encoding="utf-8")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": URL.create("sqlite", database=str(tmp_path / "r13.sqlite")),
        "JWT_SECRET_KEY": "test-key-long-enough-for-hmac-sha256",
        "INEDITAS_CATALOGO": catalogo,
    })
    with app.app_context():
        alunos = [Estudante(nome=nome, email=f"{nome}@example.test") for nome in ("aluna", "outro")]
        for aluno in alunos:
            aluno.set_senha(SENHA)
        db.session.add_all(alunos)
        db.session.commit()
        app.config["STUDENT_IDS"] = [aluno.id for aluno in alunos]
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, nome="aluna"):
    logado = client.post("/api/login", json={"email": f"{nome}@example.test", "senha": SENHA})
    assert logado.status_code == 200
    return {"Authorization": f"Bearer {logado.get_json()['token']}"}


def criar(client, headers, **opcoes):
    dados = {"mode": "training", "source": "authorial", "subject": "etica", "quantity": 1}
    dados.update(opcoes)
    if dados["mode"] != "training":
        dados.pop("subject", None)
    return client.post(f"{BASE}/sessoes", headers=headers, json=dados)


def correcao(client, headers, sessao, respostas):
    return client.post(f"{BASE}/sessoes/{sessao['id']}/corrigir", headers=headers, json={
        "answers": respostas,
        "score": 80,
    })


def pendentes(client, headers):
    resposta = client.get(f"{BASE}/revisao", headers=headers)
    assert resposta.status_code == 200
    return resposta.get_json()["total_pending"]


def test_catalogo_conta_capacidade_e_nao_expoe_solucoes(app, client):
    resposta = client.get(f"{BASE}/catalogo")
    dados = resposta.get_json()
    assert resposta.status_code == 200
    assert dados["total"] == 3
    assert dados["subjects"] == [
        {"subject": "civil", "facil": 1, "media": 0, "dificil": 0},
        {"subject": "etica", "facil": 1, "media": 1, "dificil": 0},
    ]
    gabaritos = carregar_gabaritos()
    assert sum(len(questoes) for questoes in gabaritos.values()) == 720
    assert sum(materia["total"] for materia in dados["official_subjects"]) == sum(
        q["correta"] is not None for questoes in gabaritos.values() for q in questoes.values()
    )
    assert "correta" not in resposta.text
    assert "gabarito" not in resposta.text
    assert client.get("/static/data/questoes_autorais.json").status_code == 404
    assert client.get("/app/data/questoes_autorais.json").status_code == 404
    Path(app.config["INEDITAS_CATALOGO"]).unlink()
    vazio = client.get(f"{BASE}/catalogo").get_json()
    assert vazio["total"] == 0
    assert vazio["subjects"] == []
    assert vazio["official_subjects"] == dados["official_subjects"]
    Path(app.config["INEDITAS_CATALOGO"]).write_text("inválido", encoding="utf-8")
    assert client.get(f"{BASE}/catalogo").status_code == 503


def test_treino_isola_contas_e_preserva_snapshots(app, client):
    assert criar(client, {}).status_code == 401
    assert client.get(f"{BASE}/revisao").status_code == 401
    headers = login(client)
    outro = login(client, "outro")
    criada = criar(client, headers, difficulty="facil")
    assert criada.status_code == 201
    assert criada.headers["Cache-Control"] == "no-store"
    sessao = criada.get_json()
    identificador = sessao["questions"][0]["id"]
    assert identificador == "AUT-SINTETICA-1"
    assert sessao["questions"][0]["estado_revisao"] == "AGUARDANDO_REVISAO_INDEPENDENTE"
    url = f"{BASE}/sessoes/{sessao['id']}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=outro).status_code == 404
    assert correcao(client, outro, sessao, {identificador: "a"}).status_code == 404
    assert client.get(url, headers=headers).get_json() == sessao
    assert all(campo not in criada.text for campo in ("correta", "gabarito", "referencias", "MARCADOR_INTERNO"))
    assert correcao(client, headers, sessao, {"AUT-ALHEIA": "a"}).status_code == 400
    assert correcao(client, headers, sessao, {identificador: ["a"]}).status_code == 400
    exportado = client.get("/api/perfil/dados", headers=headers).get_json()
    assert len(exportado["sessoes_ineditas"]) == 1
    exportado = exportado["sessoes_ineditas"][0]
    assert exportado["respostas"] is None or exportado["respostas"] == []
    assert exportado["questoes"] == [identificador]
    assert "gabarito" not in exportado

    # Uma geração retirada do catálogo ainda corrige e reabre tentativas existentes.
    Path(app.config["INEDITAS_CATALOGO"]).unlink()
    corrigida = correcao(client, headers, sessao, {identificador: "a"})
    assert corrigida.status_code == 200
    resultado = corrigida.get_json()
    assert resultado["score"] == resultado["total_questions"] == 1
    assert resultado["answers"] == {identificador: "a"}
    solucao = resultado["solutions"][identificador]
    assert solucao["correta"] == "a"
    assert set(solucao["gabarito"]["alternativas"]) == set("abcd")
    assert solucao["referencias"][0]["trecho"] == "Citação de teste"
    assert "MARCADOR_INTERNO" not in corrigida.text
    assert correcao(client, headers, sessao, {identificador: "d"}).get_json() == resultado
    assert client.get(url, headers=headers).get_json()["result"] == resultado
    assert client.get(url, headers=outro).status_code == 404
    assert client.post("/api/sessao/sair", headers=headers).status_code == 204
    assert client.get(url, headers=headers).status_code == 401


@pytest.mark.parametrize("opcoes", [
    {"quantity": True},
    {"quantity": 0},
    {"quantity": 81},
    {"mode": "review", "source": "mixed", "quantity": 2},
    {"mode": "review", "difficulty": "facil"},
    {"mode": "desconhecido"},
    {"difficulty": "impossivel"},
    {"subject": 1},
    {"source": "mixed", "quantity": 1},
    {"subjects": ["civil"]},
    {"mode": "simulation", "subject": None, "subjects": []},
    {"mode": "simulation", "subject": None, "subjects": ["civil", "civil"]},
    {"mode": "simulation", "subject": None, "subjects": [{}]},
])
def test_rejeita_parametros_invalidos(client, opcoes):
    assert criar(client, login(client), **opcoes).status_code == 400


def test_simulado_varia_materias_e_analisa_disponibilidade(client):
    headers = login(client)
    insuficiente = criar(client, headers, mode="simulation", difficulty="facil", quantity=3)
    assert insuficiente.status_code == 409
    assert insuficiente.get_json()["available"] == 2
    assert criar(client, headers, source="mixed", quantity=2, difficulty="dificil").get_json()["available"] == 0

    simulada = criar(client, headers, mode="simulation", quantity=2)
    assert simulada.status_code == 201
    questoes = simulada.get_json()["questions"]
    assert {questao["subject"] for questao in questoes} == {"etica", "civil"}
    assert len({questao["id"] for questao in questoes}) == 2

    mista = criar(client, headers, mode="simulation", source="mixed", quantity=8, difficulty="facil")
    assert mista.status_code == 201
    questoes = mista.get_json()["questions"]
    assert len({questao["id"] for questao in questoes}) == 8
    autorais = [questao for questao in questoes if questao["source"] == "authorial"]
    assert len(autorais) == 2
    assert all(questao["difficulty"] == "facil" for questao in autorais)
    gabaritos = carregar_gabaritos()
    for pergunta in (questao for questao in questoes if questao["source"] == "official"):
        oficial = gabaritos[pergunta["edition"]][pergunta["question_id"]]
        assert oficial["correta"] is not None
        assert oficial["materia"] == pergunta["subject"]


def test_simulado_filtra_as_duas_origens_pelas_materias_escolhidas(client):
    headers = login(client)
    filtros = {"mode": "simulation", "source": "mixed", "subjects": ["civil"], "difficulty": "facil"}
    resposta = criar(client, headers, quantity=8, **filtros)
    assert resposta.status_code == 201
    questoes = resposta.get_json()["questions"]
    assert {questao["subject"] for questao in questoes} == {"civil"}
    assert {questao["source"] for questao in questoes} == {"authorial", "official"}
    assert [questao["difficulty"] for questao in questoes if questao["source"] == "authorial"] == ["facil"]

    filtros.update(subjects=["etica", "civil"], source="authorial")
    resposta = criar(client, headers, quantity=2, **filtros)
    assert resposta.status_code == 201
    assert {questao["subject"] for questao in resposta.get_json()["questions"]} == {"civil", "etica"}

    filtros.update(subjects=["etica"], source="authorial")
    resposta = criar(client, headers, quantity=2, **filtros)
    assert resposta.status_code == 409
    assert resposta.get_json()["available"] == 1


def test_historico_estatisticas_e_revisao_em_treino_misto(app, client):
    headers = login(client)
    antiga = client.post("/api/simulados/salvar", headers=headers, json={
        "edition": "39", "total_questions": 1, "score": 1,
        "answers": [{"question_id": 1, "selected_option": carregar_gabaritos()[39][1]["correta"]}],
    })
    assert antiga.status_code == 201
    sessao = criar(client, headers, source="mixed", difficulty="facil", quantity=2).get_json()
    questoes = {questao["source"]: questao for questao in sessao["questions"]}
    autoral = questoes["authorial"]
    oficial = questoes["official"]
    assert autoral["subject"] == oficial["subject"] == "etica"
    letra_oficial = carregar_gabaritos()[oficial["edition"]][oficial["question_id"]]["correta"]
    errada = next(letra for letra in "abcd" if letra != letra_oficial)
    resultado = correcao(client, headers, sessao, {autoral["id"]: "b", oficial["id"]: errada})
    assert resultado.get_json()["score"] == 0
    assert resultado.get_json()["solutions"][oficial["id"]] == {"correta": letra_oficial}
    historico = client.get("/api/simulados/historico", headers=headers)
    recente, legado = historico.get_json()
    assert historico.headers["X-Total-Count"] == "2"
    assert recente["authorial_session_id"] == sessao["id"]
    assert recente["authorial_mode"] == "training"
    assert recente["authorial_source"] == "mixed"
    assert "authorial_session_id" not in legado
    assert {resposta["question_id"] for resposta in recente["answers"]} == {
        autoral["id"], oficial["question_id"],
    }
    stats = client.get("/api/estatisticas", headers=headers).get_json()
    assert stats["completed_simulations"] == 2
    assert stats["questions_answered"] == 3
    assert stats["evolution"][-1]["authorial_session_id"] == sessao["id"]

    assert pendentes(client, headers) == 1
    assert pendentes(client, login(client, "outro")) == 0
    revisao = criar(client, headers, mode="review").get_json()
    assert revisao["questions"] == [autoral]
    assert correcao(client, headers, revisao, {autoral["id"]: "a"}).get_json()["score"] == 1
    assert pendentes(client, headers) == 0
    assert criar(client, headers, mode="review").status_code == 409
    stats = client.get("/api/estatisticas", headers=headers).get_json()
    assert stats["completed_simulations"] == 2

    erros_oficiais = client.get("/api/revisao/erros", headers=headers).get_json()["questions"]
    assert [(erro["edition"], erro["question_id"]) for erro in erros_oficiais] == [
        (oficial["edition"], oficial["question_id"]),
    ]
    respondeu = client.post("/api/revisao/salvar", headers=headers, json={"answers": [{
        "edition": oficial["edition"], "question_id": oficial["question_id"],
        "selected_option": letra_oficial,
    }]})
    assert respondeu.status_code == 201
    assert client.get("/api/revisao/erros", headers=headers).get_json()["questions"] == []

    with app.app_context():
        assert ResultadoSimulado.query.count() == 2


def test_brancos_nao_entram_na_fila(client):
    headers = login(client)
    sessao = criar(client, headers, mode="simulation", quantity=3).get_json()
    corrigida = correcao(client, headers, sessao, {}).get_json()
    assert corrigida["total_questions"] == 3
    assert corrigida["score"] == 0
    assert corrigida["answers"] == {}
    assert len(corrigida["solutions"]) == 3
    assert pendentes(client, headers) == 0


def test_admin_rotula_simulado_em_branco_sem_expor_gabarito(app, client):
    _, admin_id = app.config["STUDENT_IDS"]
    with app.app_context():
        db.session.get(Estudante, admin_id).is_admin = True
        db.session.commit()
    admin = login(client, "outro")
    headers = login(client)
    sessao = criar(client, headers, mode="simulation", quantity=3).get_json()
    assert correcao(client, headers, sessao, {}).status_code == 200

    painel = client.get("/api/admin/dashboard", headers=admin)
    assert painel.status_code == 200
    aluna = next(conta for conta in painel.get_json()["students"] if conta["name"] == "aluna")
    registro = aluna["simulations"][0]
    assert registro["authorial_session_id"] == sessao["id"]
    assert registro["authorial_mode"] == "simulation"
    assert registro["authorial_source"] == "authorial"
    assert registro["answers"] == []
    assert "solutions" not in painel.text
    assert client.get(f"{BASE}/sessoes/{sessao['id']}", headers=admin).status_code == 404


def test_duas_correcoes_concorrentes_gravam_uma_vez(app, client, monkeypatch):
    headers = login(client)
    sessao = criar(client, headers).get_json()
    questao_id = sessao["questions"][0]["id"]
    barreira = Barrier(2, timeout=10)
    obter = ineditas.sessao_do_aluno

    def ler_sessao(identificador, estudante_id):
        encontrada = obter(identificador, estudante_id)
        if encontrada is not None and encontrada.corrigida_em is None:
            barreira.wait()
        return encontrada

    monkeypatch.setattr(ineditas, "sessao_do_aluno", ler_sessao)

    def responder(letra):
        return correcao(app.test_client(), headers, sessao, {questao_id: letra})

    with ThreadPoolExecutor(max_workers=2) as executor:
        primeira, segunda = executor.map(responder, ("a", "b"))
    assert primeira.status_code == segunda.status_code == 200
    assert primeira.get_json() == segunda.get_json()
    with app.app_context():
        assert ResultadoSimulado.query.count() == 1


def test_limpeza_concorrente_com_correcao_nao_recria_historico(app, client, monkeypatch):
    headers = login(client)
    sessao = criar(client, headers, difficulty="facil").get_json()
    lida, liberada = Event(), Event()
    obter = ineditas.sessao_do_aluno

    def ler_sessao(identificador, estudante_id):
        encontrada = obter(identificador, estudante_id)
        if encontrada is not None and encontrada.corrigida_em is None:
            lida.set()
            assert liberada.wait(10)
        return encontrada

    monkeypatch.setattr(ineditas, "sessao_do_aluno", ler_sessao)
    with ThreadPoolExecutor(max_workers=1) as executor:
        corrigindo = executor.submit(
            correcao, app.test_client(), headers, sessao, {"AUT-SINTETICA-1": "a"},
        )
        try:
            assert lida.wait(10)
            with app.app_context():
                apagar_historico(app.config["STUDENT_IDS"][0])
                db.session.commit()
        finally:
            liberada.set()
        assert corrigindo.result().status_code == 404

    with app.app_context():
        assert SessaoInedita.query.count() == 0
        assert ResultadoSimulado.query.count() == 0


def test_recorrecao_oficial_ignora_mistos_da_r13(app, client, monkeypatch):
    headers = login(client)
    sessao = criar(client, headers, source="mixed", difficulty="facil", quantity=2).get_json()
    oficial = next(q for q in sessao["questions"] if q["source"] == "official")
    correcao(client, headers, sessao, {oficial["id"]: "d"})

    def nao_recalcular(*_):
        pytest.fail("Uma resposta R13 passou pela recorreção oficial")

    monkeypatch.setattr(recorrigir_simulados, "_acerto_atual", nao_recalcular)
    with app.app_context():
        assert recorrigir_simulados.recorrigir(aplicar=True)["simulados"] == 0


def test_exclusao_propria_elimina_sessoes_e_preserva_outra_conta(app, client):
    headers = login(client)
    outro = login(client, "outro")
    sessao = criar(client, headers, difficulty="facil").get_json()
    correcao(client, headers, sessao, {"AUT-SINTETICA-1": "b"})
    revisao = criar(client, headers, mode="review").get_json()
    correcao(client, headers, revisao, {"AUT-SINTETICA-1": "a"})
    criar(client, headers)
    criar(client, outro)
    assert client.delete("/api/perfil", headers=headers, json={"senha_atual": SENHA}).status_code == 200

    aluna_id, outro_id = app.config["STUDENT_IDS"]
    with app.app_context():
        assert SessaoInedita.query.filter_by(estudante_id=aluna_id).count() == 0
        assert SessaoInedita.query.filter_by(estudante_id=outro_id).count() == 1
        assert ResultadoSimulado.query.filter_by(estudante_id=aluna_id).count() == 0


def test_migracao_e_rollback_preservam_tabelas_legadas(app, client):
    with app.app_context():
        caminho = Path(db.engine.url.database)
        aluno = Estudante.query.first()
        db.session.add(ResultadoSimulado(
            estudante_id=aluno.id, edicao_prova=39,
            questoes_totais=80, questoes_corretas=60, respostas_marcadas=[],
        ))
        db.session.commit()
        executar("reverter", caminho)
        executar("reverter", caminho)
        assert not inspect(db.engine).has_table(SessaoInedita.__tablename__)
        assert ResultadoSimulado.query.one().questoes_corretas == 60
        assert Estudante.query.count() == 2
        executar("migrar", caminho)
        executar("migrar", caminho)
        assert inspect(db.engine).has_table(SessaoInedita.__tablename__)

    headers = login(client)
    criada = criar(client, headers, difficulty="facil")
    assert criada.status_code == 201
    assert correcao(client, headers, criada.get_json(), {"AUT-SINTETICA-1": "a"}).status_code == 200
    with pytest.raises(RuntimeError, match="Preserve a tabela"):
        executar("reverter", caminho)
    with app.app_context():
        assert SessaoInedita.query.count() == 1
        assert ResultadoSimulado.query.count() == 2
