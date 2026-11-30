"""Gera app/data/gabaritos.json a partir dos arquivos de questões do frontend.

O backend corrige os simulados com este gabarito, sem confiar no resultado
enviado pelo navegador. Rode de novo sempre que uma edição for adicionada ou
um gabarito for corrigido no frontend:

    python scripts/gerar_gabaritos.py ../simu-oab/public/data
"""
import json
import re
import sys
from pathlib import Path

OPCOES = {"a", "b", "c", "d"}
PADRAO_ARQUIVO = re.compile(r"questoes_oab_(\d+)_tipo1\.json$")
DESTINO = Path(__file__).resolve().parent.parent / "app" / "data" / "gabaritos.json"


def gabarito_da_questao(questao):
    correta = str(questao.get("correta") or "").strip().lower()
    # Questões anuladas ("anulada", "*", null ou anulada: true) ficam sem
    # alternativa correta; o backend conta ponto para qualquer resposta.
    if questao.get("anulada") or correta not in OPCOES:
        return None
    return correta


def main(pasta):
    gabaritos = {}
    for arquivo in sorted(Path(pasta).glob("questoes_oab_*_tipo1.json")):
        edicao = PADRAO_ARQUIVO.search(arquivo.name)
        if not edicao:
            continue
        questoes = json.loads(arquivo.read_text(encoding="utf-8"))["questoes"]
        gabaritos[edicao.group(1)] = {
            str(questao["id"]): {
                "correta": gabarito_da_questao(questao),
                "materia": questao["materia"],
            }
            for questao in questoes
        }
    if not gabaritos:
        sys.exit(f"Nenhum arquivo de questões encontrado em {pasta}.")

    gabaritos = dict(sorted(gabaritos.items(), key=lambda item: int(item[0])))
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    DESTINO.write_text(
        json.dumps(gabaritos, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"{len(gabaritos)} edições gravadas em {DESTINO}.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Uso: python scripts/gerar_gabaritos.py <pasta public/data do frontend>")
    main(sys.argv[1])
