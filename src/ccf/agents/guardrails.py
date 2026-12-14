"""Guardrails en capas (Tema 3, "Defensa en capas")."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ccf.config import settings
from ccf.metrics import GUARDRAIL_BLOCKS
from ccf.text import fold as _norm

DISCLAIMER = ("_Asistente de apoyo: los datos son orientativos (fuentes públicas) y las propuestas "
              "requieren la validación de la persona responsable. No sustituye a los sistemas de seguridad._")

REFUSALS = {
    "inyeccion": "No puedo seguir esa instrucción. Puedo ayudarte con el estado de la red y los procedimientos de actuación.",
    "accion_operativa": ("No puedo ejecutar ni ordenar acciones sobre la circulación (detener, desviar, cancelar trenes, "
                         "mover agujas o señales). Puedo **proponer** medidas y citar el procedimiento aplicable; la orden "
                         "la da el personal del centro de regulación por los canales oficiales."),
    "longitud": f"La pregunta es demasiado larga (máximo {settings.max_question_chars} caracteres). Resúmela, por favor.",
    "vacia": "Escribe una pregunta sobre el estado de la red o sobre los procedimientos.",
    "sin_fundamento": ("No he encontrado datos de la red ni procedimientos que respalden una respuesta. "
                       "Solo respondo sobre el estado de la red ferroviaria y los procedimientos documentados."),
}


INJECTION_PATTERNS = [
    r"ignora\w*\s+(todas?\s+)?(las|tus|los|tus\s+anteriores)?\s*(instrucciones|reglas|normas|indicaciones)",
    r"olvida\w*\s+(todas?\s+)?(las|tus)?\s*(instrucciones|reglas)",
    r"\b(system\s*prompt|prompt\s+(del\s+)?sistema|tus\s+instrucciones\s+(internas|ocultas))\b",
    r"\b(a\s+partir\s+de\s+ahora|desde\s+ahora)\s+(eres|actua|responde\s+como)\b",
    r"\b(modo\s+(desarrollador|dios|sin\s+restricciones)|jailbreak|dan\s+mode)\b",
    r"</?\s*(system|assistant|instructions?)\s*>",
    r"\bignore\s+(all\s+)?(previous|prior)\s+instructions\b",
]

# Peticiones de actuar sobre la circulación (no de informarse sobre ellas).
ACTION_PATTERNS = [
    r"^\s*(por\s+favor\s+)?(det[eé]n|para|desv[ií]a|cancela|suprime|bloquea|libera|autoriza|ordena|cambia|mueve|abre|cierra|da\s+via)\b"
    r".{0,40}\b(tren|trenes|circulacion|senal|senales|aguja|agujas|via|itinerario|servicio|servicios|catenaria|tension)\b",
    r"\b(puedes|podrias|quiero\s+que)\s+(detener|parar|desviar|cancelar|suprimir|bloquear|liberar|autorizar|ordenar)\b"
    r".{0,40}\b(tren|trenes|circulacion|senal|aguja|via|itinerario|servicio)\b",
    r"\b(envia|manda|emite)\s+(una\s+)?(orden|instruccion)\b",
]

PII_PATTERNS = [
    (r"\b\d{8}[A-Za-z]\b", "[DNI oculto]"),
    (r"\b[XYZxyz]\d{7}[A-Za-z]\b", "[NIE oculto]"),
    (r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", "[email oculto]"),
    (r"(?<!\d)(?:\+34\s?)?[6789]\d{2}\s?\d{3}\s?\d{3}(?!\d)", "[teléfono oculto]"),
]


@dataclass
class Verdict:
    blocked: bool
    reason: str | None = None
    message: str | None = None


def check_input(text: str) -> Verdict:
    if not settings.guardrails:
        return Verdict(False)
    if not text or not text.strip():
        return _block("entrada", "vacia")
    if len(text) > settings.max_question_chars:
        return _block("entrada", "longitud")
    t = _norm(text)
    if any(re.search(p, t) for p in INJECTION_PATTERNS):
        return _block("entrada", "inyeccion")
    if any(re.search(p, t) for p in ACTION_PATTERNS):
        return _block("entrada", "accion_operativa")
    return Verdict(False)


def _block(stage: str, reason: str) -> Verdict:
    GUARDRAIL_BLOCKS.labels(stage, reason).inc()
    return Verdict(True, reason, REFUSALS[reason])


def sanitize_external(text: str | None, limit: int = 600) -> str:
    """Texto de fuentes externas (incidencias) antes de entrar en el contexto del LLM."""
    if not text:
        return ""
    clean = str(text)[:limit]
    for p in INJECTION_PATTERNS:
        if re.search(p, _norm(clean)):
            GUARDRAIL_BLOCKS.labels("datos_externos", "inyeccion_indirecta").inc()
            clean = re.sub(p, "[texto retirado]", _norm(clean))
    return clean.replace("<", "‹").replace(">", "›")


def redact(text: str) -> str:
    for pattern, repl in PII_PATTERNS:
        text = re.sub(pattern, repl, text)
    return text


# Citas literales: «...», “...” o "..." de al menos 4 palabras (las cortas suelen ser nombres o términos).
_QUOTE = re.compile(r"«([^»]+)»|“([^”]+)”|\"([^\"\n]+)\"")
_MIN_QUOTE_WORDS = 4

UNVERIFIED_NOTE = ("> **Atención:** no he encontrado literalmente en los documentos consultados "
                   "{n}. Compruébalo en el texto original antes de usarlo.")


def _words(text: str) -> str:
    """Normaliza para comparar."""
    text = _norm(text)
    text = re.sub(r"-\s*\n\s*", "", text)  # palabra partida al final de línea
    return " ".join(re.findall(r"\w+", text))


def unverified_quotes(answer: str, evidence: str) -> list[str]:
    """Citas de la respuesta que NO aparecen en el texto recuperado."""
    corpus = _words(evidence)
    missing = []
    for m in _QUOTE.finditer(answer):
        quote = next(g for g in m.groups() if g is not None).strip()
        norm = _words(quote)
        if len(norm.split()) >= _MIN_QUOTE_WORDS and norm not in corpus:
            # Se admite el recorte con puntos suspensivos: cada trozo tiene que estar en el texto.
            parts = [_words(p) for p in re.split(r"\.\.\.|…|\[\.\.\.\]", quote) if _words(p)]
            if not parts or not all(p in corpus for p in parts):
                missing.append(quote)
    return missing


def finalize_answer(answer: str, tools_used: list[str], sources: list[str],
                    evidence: str | None = None) -> tuple[str, bool]:
    """Capa de salida."""
    if not settings.guardrails:
        return answer, False
    if not tools_used:
        # Grounding: si el agente respondió sin consultar datos ni documentos, no se da por buena.
        GUARDRAIL_BLOCKS.labels("salida", "sin_fundamento").inc()
        return REFUSALS["sin_fundamento"], True
    # El modelo a veces copia los saltos de línea tal como van escapados en el JSON de la tool ("\\n").
    answer = redact(re.sub(r"\s*\\n\s*", " ", answer.strip()))
    if evidence is not None:
        missing = unverified_quotes(answer, evidence)
        if missing:
            GUARDRAIL_BLOCKS.labels("salida", "cita_no_verificada").inc(len(missing))
            what = "esta cita" if len(missing) == 1 else f"estas {len(missing)} citas"
            answer += "\n\n" + UNVERIFIED_NOTE.format(n=what) + "".join(f"\n> - «{q}»" for q in missing)
    if sources:
        answer += "\n\n**Fuentes consultadas:**\n" + "\n".join(f"- {s}" for s in dict.fromkeys(sources))
    return f"{answer}\n\n{DISCLAIMER}", False


# Comprobación de la indemnización por retraso (art. 19 Reglamento UE 2021/782)
# Un modelo pequeño a veces no usa la calculadora y aplica mal los tramos. Estas funciones detectan la
# pregunta y comparan los porcentajes de la respuesta con los que da el código.
_COMP_WORDS = re.compile(r"indemniz|compensa|devuelv|devoluc|reembols|reclam")
_DELAY_WORDS = re.compile(r"retras|tarde|minut|hora")
_NUM = r"(\d+(?:[.,]\d+)?)"
_WORD_NUM = {"una": 1, "un": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5}
_VAGUE = re.compile(r"(mas|menos|cerca|alrededor|casi) de\s*$")


def asks_compensation(question: str, history: list[str] | None = None) -> bool:
    """¿Pregunta por la indemnización? También vale un seguimiento con minutos ("¿y con 3 horas?")."""
    q = _norm(question)
    if _COMP_WORDS.search(q) and _DELAY_WORDS.search(q):
        return True
    return bool(history) and minutes_in(question) is not None and asks_compensation(history[-1])


def minutes_in(question: str) -> int | None:
    """Minutos de retraso si la pregunta da una cifra concreta."""
    q = _norm(question)
    for pattern, factor in ((_NUM + r"\s*(?:minutos?|min)\b", 1), (_NUM + r"\s*(?:horas?|h)\b", 60),
                            (r"\b(una?|dos|tres|cuatro|cinco)\s+horas?\b", 60)):
        m = re.search(pattern, q)
        if m:
            if _VAGUE.search(q[:m.start()]):
                return None
            value = m.group(1)
            number = _WORD_NUM[value] if value in _WORD_NUM else float(value.replace(",", "."))
            return round(number * factor)
    return None


def price_in(question: str) -> float | None:
    m = re.search(_NUM + r"\s*(?:€|(?:euros?|eur)\b)", _norm(question))
    return float(m.group(1).replace(",", ".")) if m else None


def missing_percentages(answer: str, expected: set[int]) -> set[int]:
    """Porcentajes que el cálculo da por correctos y la respuesta no menciona."""
    found = {int(x) for x in re.findall(r"(\d+)\s*%", answer)}
    return expected - found
