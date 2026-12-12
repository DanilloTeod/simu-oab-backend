"""Catálogo privado e seleção para a modalidade Questões inéditas."""
import json
from collections import Counter, defaultdict
from pathlib import Path
from random import sample, shuffle

from flask import current_app

from app.gabaritos import carregar_gabaritos
from app.validators import OPCOES_VALIDAS

ARQUIVO_CATALOGO = Path(__file__).resolve().parent / "data" / "questoes_autorais.json"
DIFICULDADES = ("facil", "media", "dificil")
CAMPOS_REFERENCIA = ("source_id", "titulo", "url", "localizador", "trecho")


class CatalogoInvalido(RuntimeError):
    """Falha de leitura ou de formato do catálogo privado."""


def carregar_autorais():
    """Lê uma geração completa do catálogo, inclusive após troca atômica."""
    caminho = Path(current_app.config["INEDITAS_CATALOGO"])
    try:
        with caminho.open(encoding="utf-8") as arquivo:
            catalogo = json.load(arquivo)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as erro:
        raise CatalogoInvalido() from erro

    try:
        if catalogo["version"] != 1 or not isinstance(catalogo["questions"], list):
            raise ValueError("Formato de catálogo incompatível.")
        registros = {questao["id"]: questao for questao in catalogo["questions"]}
        if len(registros) != len(catalogo["questions"]):
            raise ValueError("Identificadores duplicados no catálogo.")
        return {
            identificador: {
                "pergunta": {
                    "id": identificador,
                    "source": "authorial",
                    "subject": questao["disciplina"],
                    "difficulty": questao["dificuldade"],
                    "enunciado": questao["enunciado"],
                    "alternativas": questao["alternativas"],
                    "estado_revisao": questao["estado_revisao"],
                    "data_referencia_juridica": questao["data_referencia_juridica"],
                },
                "solucao": {
                    "correta": questao["correta"],
                    "gabarito": {
                        campo: questao["gabarito"][campo]
                        for campo in ("resumo", "explicacao", "alternativas")
                    },
                    "referencias": [
                        {campo: referencia[campo] for campo in CAMPOS_REFERENCIA if campo in referencia}
                        for referencia in questao["referencias"]
                    ],
                },
            }
            for identificador, questao in registros.items()
        }
    except (KeyError, TypeError, ValueError) as erro:
        raise CatalogoInvalido() from erro


def carregar_oficiais_elegiveis():
    return [
        {
            "pergunta": {
                "id": f"{edicao}:{identificador}",
                "source": "official",
                "subject": questao["materia"],
                "edition": edicao,
                "question_id": identificador,
            },
            "solucao": {"correta": questao["correta"]},
        }
        for edicao, questoes in carregar_gabaritos().items()
        for identificador, questao in questoes.items()
        if questao["correta"] in OPCOES_VALIDAS
    ]


def descrever_catalogo(autorais, oficiais):
    por_materia = defaultdict(Counter)
    for questao in autorais.values():
        pergunta = questao["pergunta"]
        por_materia[pergunta["subject"]][pergunta["difficulty"]] += 1

    oficiais_por_materia = Counter(questao["pergunta"]["subject"] for questao in oficiais)
    return {
        "total": len(autorais),
        "subjects": [
            {"subject": materia, **{nivel: contagem[nivel] for nivel in DIFICULDADES}}
            for materia, contagem in sorted(por_materia.items())
        ],
        "official_subjects": [
            {"subject": materia, "total": quantidade}
            for materia, quantidade in sorted(oficiais_por_materia.items())
        ],
    }


def sortear_variadas(questoes, quantidade, materias_ja_usadas=()):
    """Dá uma chance por matéria a cada rodada antes de repetir assunto."""
    grupos = defaultdict(list)
    for questao in questoes:
        grupos[questao["pergunta"]["subject"]].append(questao)
    for grupo in grupos.values():
        shuffle(grupo)

    selecionadas = []
    while grupos and len(selecionadas) < quantidade:
        materias = list(grupos)
        shuffle(materias)
        if not selecionadas:
            materias.sort(key=lambda materia: materia in materias_ja_usadas)

        for materia in materias:
            grupo = grupos[materia]
            selecionadas.append(grupo.pop())
            if not grupo:
                del grupos[materia]
            if len(selecionadas) == quantidade:
                break

    return selecionadas


def selecionar_questoes(autorais, oficiais, modo, origem, materias, dificuldade, quantidade):
    autorais = [
        questao for questao in autorais.values()
        if (not materias or questao["pergunta"]["subject"] in materias)
        and (dificuldade is None or questao["pergunta"]["difficulty"] == dificuldade)
    ]
    oficiais = [
        questao for questao in oficiais
        if not materias or questao["pergunta"]["subject"] in materias
    ] if origem == "mixed" else []
    disponiveis = len(autorais) + len(oficiais)
    if origem == "mixed" and not (autorais and oficiais):
        return [], 0
    if disponiveis < quantidade:
        return [], disponiveis

    quantidade_autoral = quantidade
    if origem == "mixed":
        quantidade_autoral = min(len(autorais), max((quantidade + 1) // 2, quantidade - len(oficiais)))
    quantidade_oficial = quantidade - quantidade_autoral
    if modo == "simulation":
        selecionadas = sortear_variadas(autorais, quantidade_autoral)
        materias = {questao["pergunta"]["subject"] for questao in selecionadas}
        selecionadas += sortear_variadas(oficiais, quantidade_oficial, materias)
    else:
        selecionadas = sample(autorais, quantidade_autoral) + sample(oficiais, quantidade_oficial)
    shuffle(selecionadas)
    return selecionadas, disponiveis
