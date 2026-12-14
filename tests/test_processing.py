from datetime import UTC, datetime, timedelta

from ccf.processing.cleaning import clean_positions
from ccf.processing.normalize import (
    normalize_incident,
    normalize_radar_train,
    parse_ts,
)
from tests.helpers import radar_raw


def test_parse_ts_variants():
    assert parse_ts("2026-11-17T07:24:35.980711097Z").tzinfo is not None  # nanosegundos de RadarDeTrenes
    assert parse_ts("2026-11-17T08:40:00+01:00").utcoffset() == timedelta(hours=1)
    assert parse_ts(1_700_000_000_000).year == 2023  # epoch en milisegundos
    assert parse_ts("no es una fecha") is None


def test_normalize_radar_train():
    rec = normalize_radar_train(radar_raw(delay=23, fixSource="synthetic"), "ld")
    assert rec["train_code"] == "02111"
    assert rec["delay_min"] == 23
    assert rec["position_estimated"] is True
    assert rec["next_station"] == "Ciudad Real"



def test_clean_positions_drops_and_validates():
    now = datetime.now(UTC)
    records = [normalize_radar_train(r, "ld") for r in [
        radar_raw("1", 5),
        radar_raw("1", 6),  # duplicado del mismo tren
        radar_raw("2", 3, lat=0, lon=0),  # fuera de la red
        radar_raw("3", None),  # sin retraso
        radar_raw("4", -2),  # adelanto -> 0
        radar_raw("5", 5000),  # retraso imposible
        {**radar_raw("6", 4), "timestamp": (now - timedelta(hours=2)).isoformat()},  # obsoleto
    ]]
    df, dropped = clean_positions(records, now, "test")
    assert sorted(df["train_code"]) == ["1", "4"]
    assert df.loc[df["train_code"] == "4", "delay_min"].iloc[0] == 0
    assert dropped == {"coordenadas_invalidas": 1, "sin_retraso": 1, "retraso_imposible": 1,
                       "obsoleto": 1, "duplicado": 1}


def test_clean_positions_empty():
    df, dropped = clean_positions([], datetime.now(UTC), "test")
    assert df.empty and not dropped


def test_normalize_incident_tolerant_fields():
    inc = normalize_incident({"titulo": "<b>Avería</b> en Ciudad Real", "texto": "Retrasos &amp; desvíos",
                              "estaciones": [{"name": "Ciudad Real"}], "_feed": "adif"})
    assert inc["title"] == "Avería en Ciudad Real"
    assert inc["description"] == "Retrasos & desvíos"
    assert inc["stations"] == "Ciudad Real"
    assert normalize_incident({"foo": "bar"}) is None
    # Mismo contenido -> mismo id (las incidencias se actualizan, no se duplican)
    assert normalize_incident({"title": "X", "_feed": "adif"})["incident_id"] == normalize_incident({"title": "X", "_feed": "adif"})["incident_id"]


def test_incident_same_id_in_both_feeds_is_deduplicated():
    # Caso real: Trenalia repite el aviso en /incidents y en /service-alerts con el mismo id.
    a = normalize_incident({"id": "AVISO_1", "title": "Cercanías", "text": "Retrasos en la C3", "_feed": "adif"})
    b = normalize_incident({"id": "AVISO_1", "title": "Cercanías", "text": "Retrasos en la C3", "_feed": "cercanias"})
    assert a["incident_id"] == b["incident_id"]


def test_incident_generic_title_is_completed_with_text():
    inc = normalize_incident({"id": "AVISO_2", "title": "Cercanías",
                              "text": "ASCENSOR Nº 2 DE LA ESTACION DE POZUELO ESTA FUERA DE SERVICIO."})
    assert inc["title"].startswith("Cercanías: ASCENSOR")
