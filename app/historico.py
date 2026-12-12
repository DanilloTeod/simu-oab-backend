"""Consulta e serialização dos resultados compartilhados com o histórico."""
from app.date_utils import isoformat_utc
from app.models import ResultadoSimulado, SessaoInedita


def com_origem_inedita(consulta):
    # Lê somente a origem e o vínculo, sem carregar os snapshots do catálogo.
    return consulta.outerjoin(
        SessaoInedita, SessaoInedita.resultado_id == ResultadoSimulado.id,
    ).add_columns(SessaoInedita.id, SessaoInedita.modo, SessaoInedita.origem)


def origem_inedita(identificador, modo, origem):
    if identificador is None:
        return {}
    return {
        "authorial_session_id": identificador,
        "authorial_mode": modo,
        "authorial_source": origem,
    }


def serializar_simulado(simulado, identificador, modo, origem):
    return {
        "id": simulado.id,
        "edition": simulado.edicao_prova,
        "total_questions": simulado.questoes_totais,
        "score": simulado.questoes_corretas,
        "answers": simulado.respostas_marcadas,
        "submitted_at": isoformat_utc(simulado.data_envio),
        **origem_inedita(identificador, modo, origem),
    }
