"""Genera una muestra SINTÉTICA con el mismo formato que RadarDeTrenes /fleet y Trenalia."""
from __future__ import annotations

import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "sample"
SNAPSHOTS = 8
random.seed(42)

ST = {
    "Madrid-Puerta de Atocha": (40.4066, -3.6907, "60000"),
    "Madrid-Chamartín-Clara Campoamor": (40.4722, -3.6825, "17000"),
    "Ciudad Real": (38.9813, -3.9187, "37200"),
    "Puertollano": (38.6877, -4.1122, "37300"),
    "Córdoba": (37.8889, -4.7894, "50500"),
    "Sevilla-Santa Justa": (37.3920, -5.9752, "51003"),
    "Málaga-María Zambrano": (36.7115, -4.4325, "54413"),
    "Zaragoza-Delicias": (41.6584, -0.9111, "71801"),
    "Barcelona-Sants": (41.3791, 2.1400, "71801B"),
    "Valencia-Joaquín Sorolla": (39.4597, -0.3829, "03216"),
    "Cuenca-Fernando Zóbel": (40.0356, -2.1327, "03208"),
    "Albacete-Los Llanos": (38.9990, -1.8480, "60600"),
    "Alicante-Terminal": (38.3440, -0.4950, "60911"),
    "Valladolid-Campo Grande": (41.6420, -4.7300, "10600"),
    "Segovia-Guiomar": (40.9290, -4.0950, "12100"),
    "León": (42.5940, -5.5780, "15100"),
    "Toledo": (39.8640, -4.0110, "35400"),
    "Guadalajara-Yebes": (40.5960, -3.1100, "70600"),
    "Calatayud": (41.3522, -1.6437, "70800"),
    # Cercanías Madrid
    "Getafe Centro": (40.3070, -3.7290, "18002"),
    "Parla": (40.2390, -3.7660, "35609"),
    "Alcalá de Henares": (40.4890, -3.3660, "70200"),
    "Fuenlabrada": (40.2830, -3.7950, "35602"),
    "Aranjuez": (40.0360, -3.6100, "60200"),
    "Villalba": (40.6320, -4.0080, "10100"),
    "Móstoles": (40.3270, -3.8640, "35604"),
    # Rodalies
    "Granollers Centre": (41.6040, 2.2900, "79009"),
    "Sant Vicenç de Calders": (41.1890, 1.5110, "71500"),
    "Mataró": (41.5390, 2.4440, "79600"),
    "Castelldefels": (41.2780, 1.9750, "71705"),
}

LD_ROUTES = [  # (producto, origen, intermedias, destino, cuántos trenes, retraso base)
    ("AVE", "Madrid-Puerta de Atocha", ["Ciudad Real", "Puertollano", "Córdoba"], "Sevilla-Santa Justa", 6, 2),
    ("Avlo", "Madrid-Puerta de Atocha", ["Ciudad Real", "Puertollano", "Córdoba"], "Málaga-María Zambrano", 3, 2),
    ("AVE", "Madrid-Puerta de Atocha", ["Guadalajara-Yebes", "Calatayud", "Zaragoza-Delicias"], "Barcelona-Sants", 6, 1),
    ("AVE", "Madrid-Chamartín-Clara Campoamor", ["Cuenca-Fernando Zóbel"], "Valencia-Joaquín Sorolla", 4, 1),
    ("Avlo", "Madrid-Puerta de Atocha", ["Cuenca-Fernando Zóbel", "Albacete-Los Llanos"], "Alicante-Terminal", 2, 1),
    ("Alvia", "Madrid-Chamartín-Clara Campoamor", ["Segovia-Guiomar", "Valladolid-Campo Grande"], "León", 3, 3),
    ("Avant", "Madrid-Puerta de Atocha", [], "Toledo", 3, 1),
    ("Media Distancia", "Madrid-Puerta de Atocha", ["Ciudad Real"], "Puertollano", 2, 4),
]
CERC_ROUTES = [  # (línea, origen, destino, trenes)
    ("C3", "Madrid-Puerta de Atocha", "Aranjuez", 5),
    ("C4", "Parla", "Alcalá de Henares", 6),
    ("C5", "Móstoles", "Fuenlabrada", 5),
    ("C10", "Villalba", "Getafe Centro", 4),
    ("R2", "Granollers Centre", "Sant Vicenç de Calders", 5),
    ("R1", "Mataró", "Castelldefels", 4),
]
DISRUPTED = {"Ciudad Real", "Puertollano"}


def interp(a, b, f):
    return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f


def position(stops, progress):
    seg = min(int(progress * (len(stops) - 1)), len(stops) - 2)
    local = progress * (len(stops) - 1) - seg
    lat, lon = interp(ST[stops[seg]], ST[stops[seg + 1]], local)
    return lat + random.uniform(-0.01, 0.01), lon + random.uniform(-0.01, 0.01), stops[seg], stops[seg + 1]


def build():
    trains_ld, trains_c = [], []
    code = 2000
    for product, o, mids, d, n, base in LD_ROUTES:
        stops = [o, *mids, d]
        for k in range(n):
            code += 37
            trains_ld.append({"product": product, "stops": stops, "code": f"{code:05d}",
                              "p0": (k + 0.5) / (n + 0.5), "base": base, "through": bool(set(stops) & DISRUPTED),
                              "anomalous": product == "Alvia" and k == 1})
    for line, o, d, n in CERC_ROUTES:
        for k in range(n):
            code += 11
            trains_c.append({"line": line, "stops": [o, d], "code": f"{20000 + code:05d}", "p0": (k + 0.3) / n})
    return trains_ld, trains_c


def snapshot(i, trains_ld, trains_c):
    ld, cc = [], []
    for t in trains_ld:
        p = min(t["p0"] + i * 0.012, 0.98)
        lat, lon, prev, nxt = position(t["stops"], p)
        delay = max(0, t["base"] + random.choice([0, 0, 1, 2, -1]))
        if t["through"] and p > 0.15:
            delay += 12 + i * 4 + random.randint(0, 6)  # la incidencia empeora con el tiempo
        if t["anomalous"]:  # un Alvia concreto con un retraso fuera de lo normal
            delay = 48 + i
        ld.append({
            "id": f"ld-{t['code']}", "trainCode": t["code"], "type": "ld",
            "latitude": round(lat, 6), "longitude": round(lon, 6), "timestamp": None,
            "originName": t["stops"][0], "destinationName": t["stops"][-1],
            "originCode": ST[t["stops"][0]][2], "destinationCode": ST[t["stops"][-1]][2],
            "currentStationCode": ST[prev][2], "nextStationCode": ST[nxt][2], "nextStationName": nxt,
            "productName": t["product"], "delayMinutes": delay, "accessible": True,
            "fixSource": "gps", "speed": random.randint(120, 300) if t["product"] in ("AVE", "Avlo") else random.randint(80, 200),
        })
    for t in trains_c:
        p = (t["p0"] + i * 0.03) % 0.97
        lat, lon, prev, nxt = position(t["stops"], p)
        delay = random.choice([0, 0, 0, 0, 1, 2, 3, 6])
        cc.append({
            "id": f"c-{t['code']}", "trainCode": t["code"], "type": "commuter",
            "latitude": round(lat, 6), "longitude": round(lon, 6), "timestamp": None,
            "originName": t["stops"][0], "destinationName": t["stops"][1],
            "nextStationName": nxt, "nextStationCode": ST[nxt][2], "productName": "Cercanías",
            "line": t["line"], "delayMinutes": delay, "accessible": True,
        })
    # Un registro defectuoso a propósito, para que se vea la limpieza en acción.
    cc.append({"id": "c-roto", "trainCode": "", "type": "commuter", "latitude": 0, "longitude": 0, "delayMinutes": None})
    return {"synthetic": True, "ld": ld, "commuter": cc}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("fleet_*.json"):
        old.unlink()
    trains_ld, trains_c = build()
    for i in range(SNAPSHOTS):
        (OUT / f"fleet_sample_{i:02d}.json").write_text(json.dumps(snapshot(i, trains_ld, trains_c), ensure_ascii=False), "utf-8")
    incidents = {"synthetic": True, "incidents": [
        {"id": "SAMPLE-ADIF-001", "title": "Incidencia en la infraestructura entre Ciudad Real y Puertollano",
         "description": "Avería en las instalaciones de seguridad. Los trenes de alta velocidad entre Madrid y "
                        "Andalucía circulan con limitación temporal de velocidad. Se prevén retrasos.",
         "type": "infraestructura", "stations": ["Ciudad Real", "Puertollano"], "start": None},
        {"id": "SAMPLE-CERC-002", "title": "Obras en Villalba: servicio por vía única en horario nocturno",
         "description": "Durante la noche los trenes de la línea C10 circularán por vía única entre Villalba y Torrelodones.",
         "kind": "single", "lines": ["C10"], "stations": ["Villalba"]},
    ]}
    (OUT / "incidents.json").write_text(json.dumps(incidents, ensure_ascii=False, indent=1), "utf-8")
    print(f"Muestra sintética generada en {OUT} ({SNAPSHOTS} instantáneas)")


if __name__ == "__main__":
    main()
