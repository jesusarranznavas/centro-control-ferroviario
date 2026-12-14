"""RAG, agente y analista con un modelo falso (sin Ollama)."""
from langchain_core.messages import AIMessage

from ccf.agents.agent import RailAgent
from ccf.agents.analyst import analyze_alert
from ccf.ingest.pipeline import ingest_fleet, ingest_incidents, run_detection
from ccf.ingest.sources import OfflineReplay
from ccf.rag.index import build_index, get_retriever
from ccf.rag.loader import load_documents
from ccf.storage import db


def _prepare(tmp_env):
    replay = OfflineReplay()
    engine = db.get_engine()
    ingest_incidents(engine, replay)
    ingest_fleet(engine, replay)
    run_detection(engine)
    build_index()
    return engine


def test_loader_chunks_by_section_with_citation():
    chunks = load_documents()
    assert len(chunks) >= 10
    assert all(c.source not in ("LEEME.md", "fuentes.json") for c in chunks)
    assert any("Incidencias de infraestructura" in c.citation for c in chunks)
    # El título de cada documento sale de fuentes.json
    assert any(c.title.startswith("Manual de actuación del Centro de Control") for c in chunks)


BOE_PAGE = """BOLETÍN OFICIAL DEL ESTADO
LEGISLACIÓN CONSOLIDADA
Página 20
1.1.1.1. Objeto del Reglamento ........................ 12
1.1.1.6. Transmisión del servicio.
El personal saliente deberá entregar a su relevo la documentación reglamentaria y toda la información
necesaria relacionada con la seguridad.
1.1.1.7. Criterios generales de operación de trenes.
Para que un tren pueda iniciar servicio es necesario que disponga de radiotelefonía operativa, de acuerdo
con el artículo 3.3.3.5, es decir, en las condiciones fijadas.
"""

DOUE_PAGE = """ES 17.5.2021 Diario Oficial de la Unión Europea L 172/18
Artículo 17
Responsabilidad por retrasos, pérdida de enlaces y cancelaciones
Los viajeros podrán exigir una indemnización por el retraso a la empresa ferroviaria, conforme al
artículo 32 de dicha Directiva, sin perder su derecho al transporte.
ANEXO I
Extracto de las Reglas Uniformes
Artículo 11
Supresión y retraso de un tren. Enlaces perdidos
El transportista estará obligado a certificar en el título de transporte la supresión o el retraso del tren.
CUADRO DE CORRESPONDENCIAS
TABLA DE CORRESPONDENCIAS
Artículo 16 Artículo 18
"""


def test_loader_chunks_official_regulations():
    from pathlib import Path

    from ccf.rag.loader import chunk_articles

    rcf = chunk_articles([(20, BOE_PAGE)], Path("rcf.pdf"), "Reglamento de Circulación Ferroviaria")
    sections = [c.section for c in rcf]
    # Apartados numerados del RCF; la línea del índice y la mención "artículo 3.3.3.5" no abren sección
    assert sections == ["1.1.1.6. Transmisión del servicio", "1.1.1.7. Criterios generales de operación de trenes"]
    assert rcf[0].citation == "Reglamento de Circulación Ferroviaria — 1.1.1.6. Transmisión del servicio, pág. 20"
    assert not any("BOLETÍN OFICIAL" in c.text for c in rcf)  # cabeceras de página eliminadas

    ue = chunk_articles([(18, DOUE_PAGE)], Path("ue.pdf"), "Reglamento (UE) 2021/782")
    sections = [c.section for c in ue]
    # Título en la línea siguiente, artículos del anexo identificados y la tabla final descartada
    assert "Artículo 17. Responsabilidad por retrasos, pérdida de enlaces y cancelaciones" in sections
    assert "Anexo I, Artículo 11. Supresión y retraso de un tren. Enlaces perdidos" in sections
    assert not any("Artículo 18" in s or "Artículo 32" in s for s in sections)
    assert not any("Diario Oficial" in c.text for c in ue)


def test_retrieval_finds_relevant_procedure(tmp_env):
    build_index()
    hits = get_retriever().search("varios trenes acumulan retraso en la misma zona y empeora", k=2)
    assert hits and "Propagación" in hits[0].section


def test_retriever_survives_reindex_from_another_process(tmp_env):
    build_index()
    old = get_retriever()  # la API guarda este objeto mientras el servicio setup vuelve a indexar
    build_index()
    assert old.search("varios trenes acumulan retraso en la misma zona y empeora", k=1)


def test_agent_uses_tools_and_cites(tmp_env, scripted_llm):
    _prepare(tmp_env)
    llm = scripted_llm(
        AIMessage(content="", tool_calls=[{"name": "trenes_con_retraso", "args": {"min_retraso": 30}, "id": "c1"}]),
        AIMessage(content="", tool_calls=[{"name": "buscar_procedimiento", "args": {"consulta": "incidencia infraestructura"}, "id": "c2"}]),
        AIMessage(content="Hay varios AVE con más de 30 minutos de retraso por la incidencia."),
    )
    ans = RailAgent(llm=llm).ask("¿Qué trenes llevan más de 30 minutos y qué hago?")
    assert ans.tools_used == ["trenes_con_retraso", "buscar_procedimiento"]
    assert not ans.blocked
    assert "Fuentes consultadas" in ans.text
    assert any("Manual de actuación" in s for s in ans.sources)
    assert any("RadarDeTrenes" in s for s in ans.sources)
    assert ans.fragments and all({"fuente", "texto"} <= f.keys() for f in ans.fragments)


def test_agent_answer_without_tools_is_rejected(tmp_env, scripted_llm):
    llm = scripted_llm(AIMessage(content="La capital de Francia es París."))
    ans = RailAgent(llm=llm).ask("¿Cuál es la capital de Francia?")
    assert ans.blocked and ans.block_reason == "sin_fundamento"


def test_agent_blocks_before_calling_llm(tmp_env, scripted_llm):
    llm = scripted_llm(AIMessage(content="no debería llamarse"))
    ans = RailAgent(llm=llm).ask("Detén el tren 02111")
    assert ans.blocked and llm.calls == 0


def test_agent_survives_llm_failure(tmp_env):
    # Un LLM que falla al invocarse: el agente devuelve un mensaje en vez de romper la API.
    from tests.conftest import ScriptedChatModel

    class Exploding(ScriptedChatModel):
        def _generate(self, *a, **k):
            raise ConnectionError("Ollama apagado")

    ans = RailAgent(llm=Exploding(responses=[])).ask("¿Cómo está la red?")
    assert "no está disponible" in ans.text


def test_analyst_filters_invented_sources(tmp_env):
    engine = _prepare(tmp_env)
    alert = next(a for a in db.list_alerts(engine) if a["kind"] == "incidencia_multiservicio")

    class FakeStructured:
        def invoke(self, _messages):
            return {"resumen": "Incidencia con retrasos", "causa_probable": "Avería en instalaciones",
                    "impacto": "11 servicios", "acciones_propuestas": ["Agrupar servicios"],
                    "procedimiento_aplicable": "6", "fuentes": ["Documento inventado §99"], "nivel_confianza": "media"}

    class FakeLLM:
        def with_structured_output(self, schema):
            return FakeStructured()

    res = analyze_alert(alert, llm=FakeLLM())
    assert res.generated_by == "llm"
    assert "Documento inventado §99" not in res.report.fuentes
    assert res.report.fuentes and set(res.report.fuentes) <= set(res.retrieved_sources)
    assert res.requires_human_approval


def test_analyst_falls_back_to_template(tmp_env):
    engine = _prepare(tmp_env)
    alert = db.list_alerts(engine)[0]

    class DownLLM:
        def with_structured_output(self, schema):
            raise ConnectionError("Ollama apagado")

    res = analyze_alert(alert, llm=DownLLM())
    assert res.generated_by == "plantilla"
    assert res.report.acciones_propuestas


def test_estado_red_gives_counts_not_only_shares(tmp_env):
    # Un modelo pequeño confundía "total" con "trenes con retraso": la tool entrega el recuento hecho.
    import json

    from ccf.agents.tools import estado_red

    engine = _prepare(tmp_env)
    red = json.loads(estado_red())["red"]
    current = db.current_positions(engine)
    assert red["trenes_en_circulacion"] == len(current)
    assert red["trenes_con_retraso_de_5_min_o_mas"] == int((current["delay_min"] >= 5).sum())
    assert red["trenes_con_retraso_de_5_min_o_mas"] + red["trenes_puntuales"] == len(current)
    assert sum(s["trenes_en_circulacion"] for s in red["por_servicio"].values()) == len(current)


def test_indemnizacion_applies_article_19_in_code():
    import json

    from ccf.agents.tools import indemnizacion_por_retraso

    def pct(m):
        return json.loads(indemnizacion_por_retraso(m))["porcentaje"]

    assert (pct(59), pct(60), pct(90), pct(119), pct(120), pct(180)) == (0, 25, 25, 25, 50, 50)
    assert json.loads(indemnizacion_por_retraso(90, 80))["importe_eur"] == 20.0
    vague = json.loads(indemnizacion_por_retraso())  # "más de una hora": no se elige tramo, se dan los dos
    assert "porcentaje" not in vague and "25 %" in vague["resultado"] and "50 %" in vague["resultado"]
    assert "Artículo 19" in vague["fuente"]


def test_article_19_quote_matches_the_official_document():
    # El texto literal de la tool tiene que estar de verdad en el PDF indexado (lo comprueba el guardrail de citas).
    import json

    from ccf.agents.guardrails import unverified_quotes
    from ccf.agents.tools import indemnizacion_por_retraso
    from ccf.rag.loader import load_documents

    official = "\n".join(c.text for c in load_documents() if "Artículo 19." in c.section and "2021/782" in c.citation)
    assert official, "el Reglamento (UE) 2021/782 no está en docs_rag"
    data = json.loads(indemnizacion_por_retraso(90))
    assert unverified_quotes(f"«{data['texto_literal']}»", official) == []


def test_memory_passes_previous_questions():
    from ccf.agents.agent import with_context

    msg = with_context("¿Y con 90?", ["¿Cuánto se paga con 150 minutos?"])
    assert "150 minutos" in msg and msg.endswith("¿Y con 90?")
    assert with_context("hola", None) == "hola"


def test_compensation_check_corrects_wrong_tranche():
    # Es el error real de qwen3:8b: "más de una hora" -> solo 50 %. El código añade el resultado correcto.
    from ccf.agents.agent import compensation_check

    wrong = "Con más de una hora de retraso corresponde el 50 % del precio del billete."
    text, info = compensation_check("¿Qué indemnización hay con más de una hora de retraso?", wrong, ["buscar_procedimiento"])
    assert info["check"] == "indemnizacion_corregida" and "no coincide" in text and "25 %" in text
    text, info = compensation_check("Con 90 minutos, ¿cuánto se devuelve?", "Corresponde el 50 %.", ["indemnizacion_por_retraso"])
    assert info["check"] == "indemnizacion_corregida" and "25 %" in text.split("no coincide")[1]
    ok = "Con 90 minutos corresponde el 25 % del billete."
    assert compensation_check("Con 90 minutos, ¿cuánto se devuelve?", ok, ["indemnizacion_por_retraso"]) == (ok, None)
    text, info = compensation_check("Con 90 minutos, ¿cuánto se devuelve?", ok, ["buscar_procedimiento"])
    assert info["check"] == "indemnizacion_confirmada"


def test_agent_streams_progress_events(tmp_env, scripted_llm):
    _prepare(tmp_env)
    llm = scripted_llm(
        AIMessage(content="", tool_calls=[{"name": "estado_red", "args": {}, "id": "c1"}]),
        AIMessage(content="La red funciona con normalidad."),
    )
    events = list(RailAgent(llm=llm).ask_stream("¿Cómo está la red?"))
    kinds = [(e["type"], e.get("stage") or e.get("name")) for e in events]
    assert kinds[0] == ("status", "analizando") and ("tool", "estado_red") in kinds
    assert ("status", "redactando") in kinds and ("status", "comprobando") in kinds
    assert events[-1]["type"] == "final" and "normalidad" in events[-1]["answer"].text
