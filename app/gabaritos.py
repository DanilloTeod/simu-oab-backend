"""Gabarito oficial usado para corrigir os simulados no servidor.

O arquivo app/data/gabaritos.json é gerado por scripts/gerar_gabaritos.py a
partir das questões do frontend.
"""
import json
from functools import lru_cache
from pathlib import Path

ARQUIVO_GABARITOS = Path(__file__).resolve().parent / "data" / "gabaritos.json"


@lru_cache(maxsize=1)
def carregar_gabaritos():
    dados = json.loads(ARQUIVO_GABARITOS.read_text(encoding="utf-8"))
    return {
        int(edicao): {int(qid): questao for qid, questao in questoes.items()}
        for edicao, questoes in dados.items()
    }


def gabarito_da_edicao(edicao):
    """Retorna {question_id: {"correta", "materia"}} ou None se não existir."""
    return carregar_gabaritos().get(edicao)


def resposta_correta(questao, opcao):
    """Questão anulada (correta None) vale ponto para qualquer alternativa."""
    return questao["correta"] is None or opcao == questao["correta"]
