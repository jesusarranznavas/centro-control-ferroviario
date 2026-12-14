"""Carga y troceado (chunking) de la documentación de procedimientos."""
from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass
from pathlib import Path

from ccf.config import settings

# Encabezado de artículo: "Artículo 19" o "Artículo 19. Indemnización", solo en una línea propia. Las menciones
# dentro del texto ("el artículo 32 de dicha Directiva") van en minúscula o siguen con más texto, y no cuentan.
ARTICLE_RE = re.compile(r"^[ \t]*(Art[íi]culo\s+\d+(?:\s*bis)?)\.?[ \t]*([A-ZÁÉÍÓÚÑ¿][^\n]{0,100})?[ \t]*$",
                        re.MULTILINE)
# Apartado numerado de al menos tres niveles con título: "1.1.1.6. Transmisión del servicio."
NUMBERED_RE = re.compile(r"^[ \t]*(\d+(?:\.\d+){2,4}\.)[ \t]+([A-ZÁÉÍÓÚÑ¿][^\n]{2,100})$", re.MULTILINE)
HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)
# Cabeceras y pies que el BOE y el DOUE repiten en cada página
NOISE_RE = re.compile(
    r"^.*(BOLET[ÍI]N OFICIAL DEL ESTADO|LEGISLACI[ÓO]N CONSOLIDADA|Diario Oficial de la Uni[óo]n Europea\s+L\s+\d+/\d+"
    r"|^\s*P[áa]gina \d+\s*$).*$\n?", re.MULTILINE | re.IGNORECASE)
ANNEX_RE = re.compile(r"^[ \t]*ANEXO\s+([IVXL]+)[ \t]*$", re.MULTILINE)
# A partir de aquí el texto ya no es normativa (tabla que relaciona artículos con la norma anterior)
STOP_RE = re.compile(r"TABLA DE CORRESPONDENCIAS", re.IGNORECASE)
SKIP_FILES = {"leeme.md", "readme.md", "fuentes.json"}


@dataclass
class Chunk:
    text: str
    source: str  # nombre de fichero
    title: str  # título del documento
    section: str
    page: int | None = None

    @property
    def citation(self) -> str:
        page = f", pág. {self.page}" if self.page else ""
        return f"{self.title} — {self.section}{page}"


def _last_before(marks: list[tuple[int, object]], pos: int, default=None):
    """Etiqueta de la última marca (posición, etiqueta) que empieza antes de `pos`."""
    i = bisect.bisect_right([start for start, _ in marks], pos)
    return marks[i - 1][1] if i else default


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    if len(text) <= size:
        return [text]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces, current = [], ""
    for p in paragraphs:
        if len(current) + len(p) + 2 <= size:
            current = f"{current}\n\n{p}" if current else p
            continue
        if current:
            pieces.append(current)
            current = current[-overlap:] + "\n\n" + p if overlap else p
        else:
            current = p
        while len(current) > size:  # párrafo larguísimo: corte por tamaño
            pieces.append(current[:size])
            current = current[size - overlap:]
    if current:
        pieces.append(current)
    return pieces


def _doc_title(text: str, path: Path) -> str:
    m = HEADING_RE.search(text)
    if m and m.group(1) == "#":
        return m.group(2).strip()
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), path.stem)
    return first[:120]


def chunk_markdown(text: str, path: Path, title: str | None = None) -> list[Chunk]:
    title = title or _doc_title(text, path)
    matches = list(HEADING_RE.finditer(text))
    chunks: list[Chunk] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        if len(body) < 40:
            continue
        section = m.group(2).strip()
        for piece in _split_long(body, settings.chunk_size, settings.chunk_overlap):
            chunks.append(Chunk(f"{section}\n{piece}", path.name, title, section))
    return chunks


def _headings(full: str) -> list[tuple[int, str]]:
    """Posición y etiqueta de cada encabezado (artículos y apartados numerados), en orden."""
    annexes = [(m.start(), f"Anexo {m.group(1)}") for m in ANNEX_RE.finditer(full)]
    found = list(annexes)  # cada anexo abre sección; los que no tienen artículos quedan con su propio nombre
    for m in ARTICLE_RE.finditer(full):
        title = (m.group(2) or "").strip()
        if not title:  # en el DOUE el título va en la línea siguiente
            nxt = full[m.end():m.end() + 160].strip().split("\n", 1)[0].strip()
            title = nxt if len(nxt) < 100 and not nxt.lower().startswith("artículo") else ""
        annex = _last_before(annexes, m.start())
        found.append((m.start(), f"{annex + ', ' if annex else ''}{m.group(1)}. {title}".strip(" .")))
    for m in NUMBERED_RE.finditer(full):
        if ".." in m.group(2):  # línea del índice ("1.1.1.1. Objeto ........ 12")
            continue
        found.append((m.start(), f"{m.group(1)} {m.group(2).strip()}".rstrip(".")))
    return sorted(found)


def chunk_articles(pages: list[tuple[int | None, str]], path: Path, title: str | None = None) -> list[Chunk]:
    """Trocea normativa por artículos o apartados, conservando la página donde empieza cada uno."""
    full = ""
    offsets: list[tuple[int, int | None]] = []
    for page, text in pages:
        offsets.append((len(full), page))
        full += NOISE_RE.sub("", text) + "\n"
    if stop := STOP_RE.search(full):
        full = full[:stop.start()]
    title = title or _doc_title(full, path)
    heads = _headings(full)
    chunks: list[Chunk] = []
    if not heads:  # sin estructura reconocible: troceado por tamaño
        for page, text in pages:
            for piece in _split_long(NOISE_RE.sub("", text), settings.chunk_size, settings.chunk_overlap):
                if len(piece.strip()) > 40:
                    chunks.append(Chunk(piece.strip(), path.name, title, "Texto", page))
        return chunks
    for i, (start, section) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(full)
        body = full[start:end].strip()
        if len(body) < 60:
            continue
        for piece in _split_long(body, settings.chunk_size, settings.chunk_overlap):
            chunks.append(Chunk(piece, path.name, title, section[:120], _last_before(offsets, start)))
    return chunks


def _titles(docs_dir: Path) -> dict[str, str]:
    """Títulos oficiales declarados en fuentes.json (nombre de fichero → título)."""
    f = docs_dir / "fuentes.json"
    if not f.exists():
        return {}
    return {name: meta["titulo"] for name, meta in json.loads(f.read_text(encoding="utf-8")).items()}


def load_documents(docs_dir: Path | None = None) -> list[Chunk]:
    docs_dir = Path(docs_dir or settings.docs_dir)
    titles = _titles(docs_dir)
    chunks: list[Chunk] = []
    for path in sorted(docs_dir.rglob("*")):
        if not path.is_file() or path.name.lower() in SKIP_FILES:
            continue
        suffix = path.suffix.lower()
        if suffix == ".md":
            chunks += chunk_markdown(path.read_text(encoding="utf-8"), path, titles.get(path.name))
        elif suffix == ".txt":
            chunks += chunk_articles([(None, path.read_text(encoding="utf-8"))], path, titles.get(path.name))
        elif suffix == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            pages = [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
            chunks += chunk_articles(pages, path, titles.get(path.name))
    return chunks
