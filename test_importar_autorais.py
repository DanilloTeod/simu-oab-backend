import json

import pytest

from scripts import importar_autorais as importador


def registro(numero, *, legada_em=None, **mudancas):
    dados = {
        "id": f"AUT-etica-TESTE-{numero:02d}",
        "tipo": "autoral",
        "disciplina": "etica",
        "assunto": "Assunto de teste",
        "subassunto": "Subassunto de teste",
        "dificuldade": "media",
        "data_referencia_juridica": "2026-12-12",
        "data_verificacao": "2026-12-12",
        "enunciado": "Enunciado sintético de teste.",
        "alternativas": dict(zip("abcd", ("um", "dois", "três", "quatro"))),
        "correta": "b",
        "gabarito": {
            "resumo": "Resumo de teste.",
            "explicacao": "Explicação de teste.",
            "alternativas": {
                letra: f"Justificativa sintética para a alternativa {letra.upper()}."
                for letra in "abcd"
            },
        },
        "referencias": [{
            "source_id": "TEXTO-TESTE",
            "localizador": "Localizador de teste",
            "trecho": "Trecho sintético para teste.",
            "url": "https://example.test/referencia",
        }],
        "autor": {"modelo": "teste"},
        "notas": "Notas privadas de teste.",
        "inspiracao_oficial": ["nenhuma"],
        "estado_revisao": "AGUARDANDO_REVISAO_INDEPENDENTE",
    }
    dados.update(mudancas)
    canonico = dados if legada_em is None else dict(dados, _arq=legada_em)
    dados["hash_integridade"] = importador.sha256(
        json.dumps(canonico, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    return dados


def preparar_lotes(base, lotes):
    pasta = base / "lotes"
    pasta.mkdir(parents=True)
    info = []
    for nome, questoes in lotes.items():
        arquivo = pasta / nome
        conteudo = "".join(
            json.dumps(item, ensure_ascii=False) + "\n" for item in questoes
        ).encode("utf-8")
        arquivo.write_bytes(conteudo)
        info.append({"arquivo": nome, "registros": len(questoes), "sha256": importador.sha256(conteudo)})
    manifesto = base / "manifesto.json"
    manifesto.write_bytes(importador.serializar({
        "lotes": info,
        "total_autorais": sum(item["registros"] for item in info),
        "metadados_privados": {"agente": "teste"},
    }))
    return ["--lotes", str(pasta), "--manifesto", str(manifesto)]


@pytest.fixture
def executar(tmp_path, capsys):
    catalogo = tmp_path / "questoes_autorais.json"

    def cli(*args):
        codigo = importador.main(list(args), catalogo=catalogo)
        saida = json.loads(capsys.readouterr().out)
        return codigo, saida

    return catalogo, cli


def test_dry_run_importacao_deterministica_e_idempotente(tmp_path, executar):
    catalogo, cli = executar
    lote = [registro(2), registro(1, legada_em="lote-1.jsonl:2")]
    args = preparar_lotes(tmp_path, {"lote-1.jsonl": lote})

    dry_codigo, dry = cli(*args, "--dry-run")
    assert dry_codigo == 0 and dry["novas_validas"] == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["lotes", "manifesto.json"]

    codigo, relatorio = cli(*args, "--aplicar")
    assert codigo == 0 and relatorio["total"] == 2 and relatorio["novas_validas"] == 2
    assert (importador.pasta_backups(catalogo) / relatorio["backup"]).exists()
    original = catalogo.read_bytes()
    esperado = [
        {campo: item[campo] for campo in importador.CAMPOS_PRODUTO}
        for item in reversed(lote)
    ]
    assert json.loads(original) == {"version": 1, "questions": esperado}

    codigo, relatorio = cli(*args, "--aplicar")
    assert codigo == 0 and relatorio["ja_importadas"] == 2
    assert relatorio["novas_validas"] == 0 and "backup" not in relatorio
    assert catalogo.read_bytes() == original
    assert len(list(importador.pasta_backups(catalogo).iterdir())) == 1


def test_importacao_incremental_e_rollback_exato(tmp_path, executar):
    catalogo, cli = executar
    args_1 = preparar_lotes(tmp_path / "primeiro", {"lote-1.jsonl": [registro(1)]})
    args_2 = preparar_lotes(tmp_path / "segundo", {"lote-2.jsonl": [registro(2), registro(1)]})
    _, primeira = cli(*args_1, "--aplicar")
    estado_anterior = catalogo.read_bytes()
    codigo, segunda = cli(*args_2, "--aplicar")
    assert codigo == 0 and segunda["total"] == 2 and segunda["ja_importadas"] == 1

    codigo, erro = cli("--rollback", primeira["backup"])
    assert codigo == 1 and "outra versão" in erro["erro"]
    assert len(json.loads(catalogo.read_bytes())["questions"]) == 2
    assert cli("--rollback", segunda["backup"]) == (0, {"resultado": "restaurado", "total": 1})
    assert catalogo.read_bytes() == estado_anterior
    assert cli("--rollback", segunda["backup"]) == (0, {"resultado": "já restaurado", "total": 1})
    assert cli("--rollback", primeira["backup"]) == (0, {"resultado": "restaurado", "total": 0})
    assert not catalogo.exists()
    assert cli("--rollback", primeira["backup"]) == (0, {"resultado": "já restaurado", "total": 0})


def test_alteracao_de_registro_e_isolamento_de_incompletos(tmp_path, executar):
    catalogo, cli = executar
    existente = preparar_lotes(tmp_path / "primeiro", {"lote-1.jsonl": [registro(1)]})
    cli(*existente, "--aplicar")
    anterior = catalogo.read_bytes()

    tamper = registro(3)
    tamper["enunciado"] = "Texto alterado após selagem."
    pendente = registro(4, estado_revisao="AGUARDANDO_FONTE")
    conflito = registro(1, correta="d")
    valido = registro(2)
    args = preparar_lotes(tmp_path / "segundo", {"lote-2.jsonl": [tamper, pendente, conflito, valido]})
    codigo, relatorio = cli(*args, "--aplicar")
    assert codigo == 1 and len(relatorio["rejeicoes"]) == 3
    assert relatorio["novas_validas"] == 1 and relatorio["total"] == 1
    assert "backup" not in relatorio
    assert catalogo.read_bytes() == anterior

    codigo, relatorio = cli(*args, "--aplicar", "--permitir-parcial")
    assert codigo == 1 and relatorio["resultado"] == "aplicado parcialmente"
    assert len(relatorio["rejeicoes"]) == 3 and relatorio["total"] == 2
    assert [item["id"] for item in json.loads(catalogo.read_bytes())["questions"]] == [
        conflito["id"], valido["id"],
    ]
    assert cli("--rollback", relatorio["backup"])[0] == 0
    assert catalogo.read_bytes() == anterior


@pytest.mark.parametrize("alteracao", [
    {"id": "39:1"},
    {"tipo": "oficial"},
    {"dificuldade": "desconhecida"},
    {"alternativas": {"a": "a", "b": "b", "c": "c"}},
    {"alternativas": dict.fromkeys("abcd", "repetida")},
    {"gabarito": {"resumo": "Faltam explicações por alternativa."}},
    {"referencias": [{"source_id": "diploma sem trecho"}]},
    {"referencias": [{"titulo": "T", "localizador": "L", "trecho": "T", "url": "javascript:alert(1)"}]},
    {"data_verificacao": "20261212"},
])
def test_rejeita_estrutura_fora_do_contrato(tmp_path, executar, alteracao):
    catalogo, cli = executar
    args = preparar_lotes(tmp_path, {"lote-1.jsonl": [registro(1, **alteracao)]})
    codigo, relatorio = cli(*args, "--aplicar")
    assert codigo == 1
    assert relatorio["novas_validas"] == 0 and relatorio["rejeicoes"][0]["local"] == "lote-1.jsonl:1"
    assert not catalogo.exists()


def test_duplicate_e_lote_adulterado(tmp_path, executar):
    catalogo, cli = executar
    args = preparar_lotes(tmp_path, {
        "lote-1.jsonl": [registro(1), registro(2)],
        "lote-2.jsonl": [registro(1), registro(3)],
        "lote-3.jsonl": [registro(4)],
    })
    arquivo = tmp_path / "lotes" / "lote-3.jsonl"
    arquivo.write_bytes(arquivo.read_bytes() + b"\n")
    codigo, relatorio = cli(*args, "--aplicar", "--permitir-parcial")
    assert codigo == 1
    assert relatorio["total"] == 2
    assert {item["local"] for item in relatorio["rejeicoes"]} == {
        "lote-1.jsonl:1", "lote-2.jsonl:1", "lote-3.jsonl",
    }
    assert len(json.loads(catalogo.read_bytes())["questions"]) == 2


def test_manifesto_com_lote_ausente_e_backup_corrompido(tmp_path, executar):
    catalogo, cli = executar
    args = preparar_lotes(tmp_path, {"lote-1.jsonl": [registro(1)]})
    arquivo = tmp_path / "lotes" / "lote-1.jsonl"
    conteudo = arquivo.read_bytes()
    arquivo.unlink()
    codigo, erro = cli(*args, "--aplicar")
    assert codigo == 1 and "divergem na lista de lotes" in erro["erro"]
    assert not catalogo.exists()

    arquivo.write_bytes(conteudo)
    _, relatorio = cli(*args, "--aplicar")
    backup = importador.pasta_backups(catalogo) / relatorio["backup"]
    backup.write_bytes(b"{}")
    anterior = catalogo.read_bytes()
    codigo, erro = cli("--rollback", relatorio["backup"])
    assert codigo == 1 and "Backup ausente ou inválido" in erro["erro"]
    assert catalogo.read_bytes() == anterior


def test_falha_ao_instalar_preserva_catalogo_e_permite_repetir(tmp_path, executar, monkeypatch):
    catalogo, cli = executar
    args = preparar_lotes(tmp_path, {"lote-1.jsonl": [registro(1)]})
    gravar = importador.gravar_atomicamente

    def falhar_no_catalogo(destino, conteudo):
        if destino == catalogo:
            raise OSError("falha no replace")
        gravar(destino, conteudo)

    with monkeypatch.context() as contexto:
        contexto.setattr(importador, "gravar_atomicamente", falhar_no_catalogo)
        codigo, erro = cli(*args, "--aplicar")
        assert codigo == 1 and "Falha de leitura ou gravação" in erro["erro"]
    assert not catalogo.exists()
    assert len(list(importador.pasta_backups(catalogo).iterdir())) == 1
    codigo, relatorio = cli(*args, "--aplicar")
    assert codigo == 0 and relatorio["total"] == 1
    assert len(list(importador.pasta_backups(catalogo).iterdir())) == 1
