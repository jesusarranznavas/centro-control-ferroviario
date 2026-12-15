import json

import pandas as pd

from ccf.anomalies.detector import (
    Thresholds,
    build_baseline,
    detect_all,
    detect_anomalous_delays,
    detect_incident_impact,
    detect_network_degradation,
    detect_propagation,
    robust_z,
    station_keys,
)
from tests.helpers import frame, history_for, train

T = Thresholds(delay_alert_min=15, delay_severe_min=30, delay_critical_min=60, anomaly_z=3.5,
               baseline_min_samples=5, propagation_min_trains=3, propagation_delay_min=10,
               incident_min_services=2, network_delayed_share=0.3)
EMPTY = pd.DataFrame(columns=["train_id", "delay_min"])


def test_robust_z():
    assert robust_z(10, 2, 2) > 2
    assert robust_z(2, 2, 0) == 0  # MAD 0 no divide por cero


def test_delay_is_anomalous_only_relative_to_its_history():
    hist = frame(history_for("A", [1, 2, 0, 1, 2, 1, 0]) + history_for("B", [18, 20, 22, 19, 21, 20, 18]))
    per_train, per_product = build_baseline(hist)
    current = frame([train("A", 20), train("B", 22)])
    alerts = detect_anomalous_delays(current, EMPTY, per_train, per_product, T)
    # A suele ir en hora: 20 min es anómalo. B va siempre con ~20 min: no lo es.
    assert [a["train_codes"] for a in alerts] == [["A"]]
    assert alerts[0]["details"]["baseline"] == "tren"


def test_no_history_uses_absolute_threshold():
    per_train, per_product = build_baseline(frame([]))
    current = frame([train("X", 20), train("Y", 35)])
    alerts = detect_anomalous_delays(current, EMPTY, per_train, per_product, T)
    assert [a["train_codes"][0] for a in alerts] == ["Y"]
    assert alerts[0]["severity"] == "alta"


def test_missing_destination_gives_valid_json():
    rows = [train("D", 80, destination=float("nan")), train("E", 5)]
    alerts = detect_all(frame(rows), EMPTY, frame([]), [], T)
    json.dumps(alerts, allow_nan=False, default=str)
    assert alerts[0]["title"] == "AVE D (Madrid-Puerta de Atocha): 80 min de retraso"


def test_critical_delay_always_alerts():
    hist = frame(history_for("C", [50, 55, 60, 52, 58]))
    per_train, per_product = build_baseline(hist)
    alerts = detect_anomalous_delays(frame([train("C", 61)]), EMPTY, per_train, per_product, T)
    assert alerts and alerts[0]["severity"] == "critica"


def test_propagation_in_same_zone_and_worsening():
    prev = frame([train("1", 5, 38.98, -3.92), train("2", 3, 38.99, -3.93)])
    current = frame([train("1", 18, 38.98, -3.92), train("2", 15, 38.99, -3.93),
                     train("3", 12, 39.0, -3.9), train("4", 20, 41.6, -0.9)])  # el 4 está en Zaragoza
    alerts = detect_propagation(current, prev, T)
    assert len(alerts) == 1
    assert sorted(alerts[0]["train_codes"]) == ["1", "2", "3"]
    assert alerts[0]["details"]["mean_growth_min"] > 0


def test_station_keys():
    keys = station_keys("Madrid-Puerta de Atocha")
    assert "atocha" in keys and "madrid" not in keys
    assert station_keys("Ciudad Real") == {"ciudad real"}


def test_incident_impact_matches_stations_and_corridor():
    current = frame([
        train("1", 12, next_station="Ciudad Real"),
        train("2", 25, next_station="Córdoba"),  # mismo corredor, ya pasó la zona y arrastra retraso
        train("3", 2, origin="Madrid-Chamartín", destination="Valencia", next_station="Cuenca"),
    ])
    inc = {"incident_id": "i1", "title": "Avería entre Ciudad Real y Puertollano", "description": "", "source": "trenalia"}
    alerts = detect_incident_impact(current, [inc], T)
    assert len(alerts) == 1
    assert sorted(alerts[0]["train_codes"]) == ["1", "2"]


def test_incident_without_delays_is_low_severity():
    current = frame([train("1", 0, next_station="Villalba"), train("2", 1, next_station="Villalba")])
    inc = {"incident_id": "i2", "title": "Obras en Villalba", "description": ""}
    assert detect_incident_impact(current, [inc], T)[0]["severity"] == "baja"


def test_network_degradation():
    rows = [train(str(i), 10 if i < 12 else 0) for i in range(30)]
    alerts = detect_network_degradation(frame(rows), T)
    assert alerts and alerts[0]["details"]["delayed_share"] == 0.4


def test_detect_all_absorbs_individual_alerts_into_group():
    current = frame([train(str(i), 35, 38.98 + i * 0.01, -3.92, next_station="Ciudad Real") for i in range(3)])
    inc = {"incident_id": "i1", "title": "Incidencia en Ciudad Real", "description": ""}
    alerts = detect_all(current, EMPTY, frame([]), [inc], T)
    kinds = [a["kind"] for a in alerts]
    assert "retraso_anomalo" not in kinds  # absorbidas por la incidencia
    assert "incidencia_multiservicio" in kinds
    # El id es estable: la misma situación no crea alertas nuevas en cada ciclo
    again = detect_all(current, EMPTY, frame([]), [inc], T)
    assert {a["alert_id"] for a in alerts} == {a["alert_id"] for a in again}


def test_accessibility_notices_do_not_create_alerts():
    current = frame([train("1", 20, next_station="Pozuelo"), train("2", 25, next_station="Pozuelo")])
    inc = {"incident_id": "i3", "kind": "access", "title": "Ascensor fuera de servicio en Pozuelo", "description": ""}
    assert detect_incident_impact(current, [inc], T) == []


def test_same_notice_repeated_per_line_gives_one_alert():
    # Caso real: Rodalies repite el aviso de Sitges para R2 Sud, R13, R14...
    current = frame([train("1", 30, next_station="Sitges"), train("2", 20, next_station="Sitges")])
    text = "Debido a una incidencia técnica en la estación de Sitges, los trenes circulan con demoras."
    incs = [{"incident_id": f"i{n}", "kind": "delay", "title": f"R{n}: aviso", "description": text} for n in (13, 14, 15)]
    assert len(detect_incident_impact(current, incs, T)) == 1


def test_informative_notice_is_never_high_severity():
    current = frame([train(str(i), 40, next_station="Mérida") for i in range(6)])
    inc = {"incident_id": "i4", "kind": "info", "title": "Títulos válidos", "description": "Trenes con destino Mérida"}
    assert detect_incident_impact(current, [inc], T)[0]["severity"] == "media"


def test_detect_all_never_returns_duplicate_ids():
    # Dos grupos de propagación muy cercanos caen en la misma celda: no puede haber ids repetidos.
    rows = [train(str(i), 20, 41.38 + (i % 3) * 0.002, 2.14 + (i // 3) * 0.4) for i in range(6)]
    alerts = detect_all(frame(rows), EMPTY, frame([]), [], T)
    ids = [a["alert_id"] for a in alerts]
    assert len(ids) == len(set(ids))
