"""Importa catálogos privados de questões autorais, sem conectar ao banco."""
import argparse
import base64
import binascii
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


CATALOGO = Path(__file__).resolve().parents[1] / "app" / "data" / "questoes_autorais.json"
VERSAO = 1
OPCOES = set("abcd")
ESTADO_PENDENTE = "AGUARDANDO_REVISAO_INDEPENDENTE"
DISCIPLINAS = set("""
    etica filosofiadodireito constitucional direitoshumanos eleitoral internacional
    financeiro tributario administrativo ambiental civil eca consumidor empresarial
    processualcivil penal processualpenal previdenciario trabalho processualtrabalho
""".split())
DIFICULDADES = {"facil", "media", "dificil"}
CAMPOS_TEXTO = (
    "id", "tipo", "disciplina", "assunto", "subassunto", "dificuldade",
    "data_referencia_juridica", "enunciado", "correta", "data_verificacao",
    "estado_revisao",
)
CAMPOS_PRODUTO = (*CAMPOS_TEXTO, "alternativas", "gabarito", "referencias")
ID = re.compile(r"AUT-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
ARQUIVO_LOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\.jsonl")
HASH = re.compile(r"[0-9a-f]{64}")


class ErroImportacao(ValueError):
    pass


def sha256(conteudo):
    return hashlib.sha256(conteudo).hexdigest()


def json_sem_duplicatas(conteudo):
    def objeto(pares):
        resultado = dict(pares)
        if len(resultado) != len(pares):
            raise ValueError("chaves repetidas")
        return resultado

    def rejeitar_constante(_):
        raise ValueError("constante inválida")

    return json.loads(conteudo, object_pairs_hook=objeto, parse_constant=rejeitar_constante)


def serializar(dados):
    return (json.dumps(dados, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def texto_valido(valor):
    return isinstance(valor, str) and bool(valor.strip())


def validar_opcoes(opcoes, minimo):
    return (
        isinstance(opcoes, dict) and opcoes.keys() == OPCOES
        and all(texto_valido(valor) and len(valor.strip()) >= minimo for valor in opcoes.values())
    )


def validar_referencia(ref):
    if not isinstance(ref, dict) or ref.keys() - {"source_id", "titulo", "localizador", "trecho", "url"}:
        return False
    if not all(texto_valido(valor) for valor in ref.values()):
        return False
    if not ref.get("localizador") or not ref.get("trecho"):
        return False
    if "url" in ref:
        try:
            url = urlsplit(ref["url"])
            if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
                return False
        except ValueError:
            return False
    return bool(ref.get("source_id") or (ref.get("titulo") and ref.get("url")))


def projetar_registro(registro):
    """Valida estrutura e conserva somente campos destinados ao produto."""
    if not isinstance(registro, dict):
        raise ErroImportacao("O registro precisa ser um objeto JSON.")
    for campo in CAMPOS_TEXTO:
        if not texto_valido(registro.get(campo)):
            raise ErroImportacao(f"Campo ausente ou inválido: {campo}.")
    if not ID.fullmatch(registro["id"]) or len(registro["id"]) > 128:
        raise ErroImportacao("Identificador autoral inválido.")
    if registro["tipo"] != "autoral":
        raise ErroImportacao("Tipo inválido.")
    if registro["disciplina"] not in DISCIPLINAS:
        raise ErroImportacao("Disciplina inválida.")
    if registro["dificuldade"] not in DIFICULDADES:
        raise ErroImportacao("Dificuldade inválida.")
    if registro["estado_revisao"] != ESTADO_PENDENTE:
        raise ErroImportacao("Estado de revisão fora do escopo de integração deste importador.")
    for campo in ("data_referencia_juridica", "data_verificacao"):
        try:
            if date.fromisoformat(registro[campo]).isoformat() != registro[campo]:
                raise ValueError()
        except ValueError:
            raise ErroImportacao(f"Data inválida: {campo}.") from None
    alternativas = registro.get("alternativas")
    if not validar_opcoes(alternativas, 1) or registro["correta"] not in OPCOES:
        raise ErroImportacao("Alternativas ou letra correta inválidas.")
    if len({re.sub(r"\W+", " ", texto.lower()).strip() for texto in alternativas.values()}) != 4:
        raise ErroImportacao("Alternativas repetidas.")
    gabarito = registro.get("gabarito")
    if (
        not isinstance(gabarito, dict) or gabarito.keys() != {"resumo", "explicacao", "alternativas"}
        or not all(texto_valido(gabarito[campo]) for campo in ("resumo", "explicacao"))
        or not validar_opcoes(gabarito["alternativas"], 40)
    ):
        raise ErroImportacao("Gabarito comentado incompleto ou inválido.")
    refs = registro.get("referencias")
    if not isinstance(refs, list) or not refs or not all(map(validar_referencia, refs)):
        raise ErroImportacao("Formato das referências inválido.")
    return {campo: registro[campo] for campo in CAMPOS_PRODUTO}


def verificar_hash_registro(registro, local):
    esperado = registro.get("hash_integridade")
    if not isinstance(esperado, str) or not HASH.fullmatch(esperado):
        raise ErroImportacao("Hash de integridade ausente ou inválido.")
    canonico = {
        chave: valor for chave, valor in registro.items()
        if chave not in {"hash_integridade", "_validacao", "_arq"}
    }
    # R12 selou com o localizador transitório e o removeu na gravação do JSONL.
    legado = dict(canonico, _arq=local)
    calculados = (
        sha256(json.dumps(dados, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        for dados in (canonico, legado)
    )
    if esperado not in calculados:
        raise ErroImportacao("Hash do registro divergente.")


def ler_manifesto(pasta, arquivo):
    try:
        manifesto = json_sem_duplicatas(arquivo.read_bytes())
    except (OSError, ValueError):
        raise ErroImportacao("Não foi possível ler o manifesto JSON de lotes.") from None
    if not isinstance(manifesto, dict) or not isinstance(manifesto.get("lotes"), list) or not manifesto["lotes"]:
        raise ErroImportacao("O manifesto precisa relacionar pelo menos um lote.")
    lotes = {}
    for lote in manifesto["lotes"]:
        if not isinstance(lote, dict):
            raise ErroImportacao("Lote inválido no manifesto.")
        nome, quantidade, digest = lote.get("arquivo"), lote.get("registros"), lote.get("sha256")
        if (
            not isinstance(nome, str) or not ARQUIVO_LOTE.fullmatch(nome) or nome in lotes
            or type(quantidade) is not int or quantidade < 1
            or not isinstance(digest, str) or not HASH.fullmatch(digest)
        ):
            raise ErroImportacao("Nome, contagem, unicidade ou SHA-256 inválido no manifesto.")
        lotes[nome] = (quantidade, digest)

    informado = manifesto.get("total_autorais")
    if type(informado) is not int or informado != sum(n for n, _ in lotes.values()):
        raise ErroImportacao("O total do manifesto diverge da soma dos lotes.")
    if not pasta.is_dir() or set(lotes) != {arquivo.name for arquivo in pasta.glob("*.jsonl")}:
        raise ErroImportacao("A pasta e o manifesto divergem na lista de lotes JSONL.")
    return lotes


def ler_lotes(pasta, lotes):
    registros, rejeicoes = [], []
    ocorrencias = Counter()
    for nome, (quantidade, digest) in sorted(lotes.items()):
        arquivo = pasta / nome
        try:
            if arquivo.is_symlink():
                raise OSError()
            conteudo = arquivo.read_bytes()
            if sha256(conteudo) != digest:
                rejeicoes.append({"local": nome, "motivo": "SHA-256 do lote divergente."})
                continue
            linhas = [
                (numero, linha) for numero, linha in enumerate(conteudo.decode("utf-8").splitlines(), 1)
                if linha.strip()
            ]
        except (OSError, UnicodeError):
            rejeicoes.append({"local": nome, "motivo": "Lote ilegível ou com codificação inválida."})
            continue

        if len(linhas) != quantidade:
            rejeicoes.append({"local": nome, "motivo": "Contagem de linhas do lote divergente."})
            continue

        for numero, linha in linhas:
            local = f"{nome}:{numero}"
            try:
                registro = json_sem_duplicatas(linha)
            except ValueError:
                rejeicoes.append({"local": local, "motivo": "JSON inválido ou com chaves repetidas."})
                continue
            identificador = registro.get("id") if isinstance(registro, dict) else None
            if isinstance(identificador, str) and ID.fullmatch(identificador) and len(identificador) <= 128:
                ocorrencias[identificador] += 1
            try:
                projetado = projetar_registro(registro)
                verificar_hash_registro(registro, local)
            except (ErroImportacao, UnicodeError) as erro:
                motivo = str(erro) if isinstance(erro, ErroImportacao) else "Registro com codificação inválida."
                rejeicoes.append({"local": local, "motivo": motivo})
                continue
            registros.append((local, projetado))
    return registros, ocorrencias, rejeicoes


def ler_catalogo(caminho):
    try:
        return caminho.read_bytes()
    except FileNotFoundError:
        return None


def registros_catalogo(conteudo):
    if conteudo is None:
        return {}
    try:
        atual = json_sem_duplicatas(conteudo)
        if (
            not isinstance(atual, dict) or atual.keys() != {"version", "questions"}
            or type(atual["version"]) is not int or atual["version"] != VERSAO
            or not isinstance(atual["questions"], list)
        ):
            raise ValueError()
        por_id = {}
        for item in atual["questions"]:
            validado = projetar_registro(item)
            if validado != item or item["id"] in por_id:
                raise ValueError()
            por_id[item["id"]] = item
        return por_id
    except ValueError:
        raise ErroImportacao("O catálogo atual está inválido. Nenhum arquivo foi alterado.") from None


def mesclar(por_id, registros, ocorrencias, rejeicoes):
    adicionadas = existentes = 0
    for local, registro in registros:
        identificador = registro["id"]
        motivo = None
        if ocorrencias[identificador] > 1:
            motivo = "Identificador repetido entre os lotes."
        elif identificador in por_id:
            if por_id[identificador] == registro:
                existentes += 1
            else:
                motivo = "Identificador já importado com conteúdo diferente."
        else:
            por_id[identificador] = registro
            adicionadas += 1
        if motivo:
            rejeicoes.append({"local": local, "id": identificador, "motivo": motivo})
    return adicionadas, existentes


@contextmanager
def exclusao_mutua(catalogo):
    """O sistema operacional libera o bloqueio mesmo se o processo parar."""
    lock = catalogo.parent / ".questoes-autorais.lock"
    with lock.open("a+b") as arquivo:
        try:
            if os.name == "nt":
                import msvcrt
                arquivo.seek(0)
                msvcrt.locking(arquivo.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(arquivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ErroImportacao("Outro processo está alterando o catálogo autoral.") from None
        yield


def gravar_atomicamente(destino, conteudo):
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destino.parent, prefix=".questoes-autorais-", suffix=".tmp", delete=False
        ) as arquivo:
            temporario = Path(arquivo.name)
            arquivo.write(conteudo)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, destino)
    finally:
        if temporario is not None:
            temporario.unlink(missing_ok=True)


def pasta_backups(catalogo):
    return catalogo.parent / ".questoes-autorais-backups"


def gravar_backup(catalogo, anterior, novo):
    dados = {
        "sha256_instalado": sha256(novo),
        "catalogo_anterior": None if anterior is None else base64.b64encode(anterior).decode("ascii"),
    }
    serializado = serializar(dados)
    pasta = pasta_backups(catalogo)
    pasta.mkdir(exist_ok=True)
    nome = f"{sha256(serializado)}.json"
    destino = pasta / nome
    if destino.exists() and destino.read_bytes() != serializado:
        raise ErroImportacao("O backup existente está corrompido. Catálogo preservado.")
    if not destino.exists():
        gravar_atomicamente(destino, serializado)
    return nome


def desfazer(catalogo, nome):
    if not nome.endswith(".json") or not HASH.fullmatch(nome[:-5]):
        raise ErroImportacao("Informe o nome do backup emitido pela importação.")
    with exclusao_mutua(catalogo):
        try:
            backup = (pasta_backups(catalogo) / nome).read_bytes()
            if sha256(backup) != nome[:-5]:
                raise ValueError()
            dados = json_sem_duplicatas(backup)
            digest = dados["sha256_instalado"]
            anterior = dados["catalogo_anterior"]
            if not HASH.fullmatch(digest):
                raise ValueError()
            anterior = None if anterior is None else base64.b64decode(anterior, validate=True)
        except (OSError, ValueError, KeyError, TypeError, binascii.Error):
            raise ErroImportacao("Backup ausente ou inválido.") from None
        total = len(registros_catalogo(anterior))
        atual = ler_catalogo(catalogo)
        if atual == anterior:
            return {"resultado": "já restaurado", "total": total}
        if atual is None or sha256(atual) != digest:
            raise ErroImportacao("O backup corresponde a outra versão do catálogo atual.")
        if anterior is None:
            catalogo.unlink()
        else:
            gravar_atomicamente(catalogo, anterior)
        return {"resultado": "restaurado", "total": total}


def importar(catalogo, pasta, manifesto, aplicar, permitir_parcial):
    lotes = ler_manifesto(pasta, manifesto)
    registros, ocorrencias, rejeicoes = ler_lotes(pasta, lotes)
    with exclusao_mutua(catalogo) if aplicar else nullcontext():
        anterior = ler_catalogo(catalogo)
        por_id = registros_catalogo(anterior)
        total_anterior = len(por_id)
        adicionadas, existentes = mesclar(por_id, registros, ocorrencias, rejeicoes)
        relatorio = {
            "resultado": "dry-run" if not aplicar else "sem alterações",
            "lotes": len(lotes),
            "total_anterior": total_anterior,
            "novas_validas": adicionadas,
            "ja_importadas": existentes,
            "rejeicoes": rejeicoes,
            "total": len(por_id),
        }
        if rejeicoes and not permitir_parcial:
            relatorio.update(resultado="rejeitado; catálogo preservado", total=total_anterior)
        elif aplicar and adicionadas:
            novo = serializar({"version": VERSAO, "questions": [por_id[id_] for id_ in sorted(por_id)]})
            relatorio["backup"] = gravar_backup(catalogo, anterior, novo)
            gravar_atomicamente(catalogo, novo)
            relatorio["resultado"] = "aplicado parcialmente" if rejeicoes else "aplicado"
        return relatorio


def main(argv=None, *, catalogo=CATALOGO):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lotes", type=Path, help="Pasta privada de arquivos JSONL.")
    parser.add_argument("--manifesto", type=Path, help="JSON com nomes, contagens e SHA-256 dos lotes.")
    acao = parser.add_mutually_exclusive_group()
    acao.add_argument("--dry-run", action="store_true", help="Valida sem escrever arquivos (padrão).")
    acao.add_argument("--aplicar", action="store_true", help="Cria backup e instala o catálogo.")
    acao.add_argument("--rollback", metavar="BACKUP", help="Restaura o backup correspondente ao catálogo atual.")
    parser.add_argument(
        "--permitir-parcial", action="store_true",
        help="Isola registros rejeitados e permite importar os registros íntegros.",
    )
    args = parser.parse_args(argv)

    if args.rollback:
        if args.lotes or args.manifesto or args.permitir_parcial:
            parser.error("--rollback usa somente o nome do backup.")
    elif not args.lotes or not args.manifesto:
        parser.error("--lotes e --manifesto são necessários para importar.")

    try:
        relatorio = (
            desfazer(catalogo, args.rollback)
            if args.rollback
            else importar(catalogo, args.lotes, args.manifesto, args.aplicar, args.permitir_parcial)
        )
    except ErroImportacao as erro:
        relatorio = {"erro": str(erro)}
    except (OSError, UnicodeError):
        relatorio = {"erro": "Falha de leitura ou gravação do catálogo autoral."}
    print(json.dumps(relatorio, ensure_ascii=True, indent=2))
    return int(bool(relatorio.get("erro") or relatorio.get("rejeicoes")))


if __name__ == "__main__":
    raise SystemExit(main())
