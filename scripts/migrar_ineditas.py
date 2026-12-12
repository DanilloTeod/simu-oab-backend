"""Instala ou reverte a tabela aditiva da R13 em um banco SQLite existente."""
import argparse
import sys
from pathlib import Path

from sqlalchemy import URL, create_engine, inspect, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import Estudante, ResultadoSimulado, SessaoInedita  # noqa: E402


def migrar_ineditas(conexao):
    existentes = inspect(conexao)
    if not all(existentes.has_table(modelo.__tablename__) for modelo in (Estudante, ResultadoSimulado)):
        raise RuntimeError("O banco não tem as tabelas de base do Simu OAB.")
    SessaoInedita.__table__.create(conexao, checkfirst=True)


def reverter_ineditas(conexao):
    tabela = SessaoInedita.__table__
    if not inspect(conexao).has_table(tabela.name):
        return
    if conexao.execute(select(tabela.c.id).limit(1)).first() is not None:
        raise RuntimeError("Há sessões de inéditas no banco. Preserve a tabela para manter o histórico.")
    tabela.drop(conexao)


def executar(acao, caminho):
    banco = caminho.resolve(strict=True)
    if not banco.is_file():
        raise ValueError("Informe um arquivo de banco SQLite existente.")
    engine = create_engine(URL.create("sqlite", database=str(banco)))
    try:
        with engine.connect() as conexao:
            # Serializa a checagem e o DDL com eventuais escritores no SQLite.
            conexao.exec_driver_sql("BEGIN IMMEDIATE")
            operacao = migrar_ineditas if acao == "migrar" else reverter_ineditas
            operacao(conexao)
            conexao.commit()
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acao", choices=("migrar", "reverter"))
    parser.add_argument("banco", type=Path, help="caminho do banco SQLite existente")
    args = parser.parse_args()
    try:
        executar(args.acao, args.banco)
    except (OSError, RuntimeError, ValueError) as erro:
        parser.exit(1, f"{erro}\n")
    print("Operação de esquema concluída.")


if __name__ == "__main__":
    main()
