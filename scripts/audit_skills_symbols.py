"""Audita las skills de Fincheck en busca de simbolos/archivos citados que ya no
existen en el codigo -- el tipo de doc-rot mas barato de detectar (y el que mas
se repitio en la sesion del 8-sep-26 de "desligar Sheets": funciones borradas
del todo pero que varias skills seguian citando como si siguieran vivas).

No entiende semantica: no detecta "la funcion existe pero nadie la llama de
verdad" (eso sigue necesitando lectura humana/agente, ver AGENTS.md). Solo
detecta el caso mas barato y mas comun: una skill menciona un simbolo o
archivo que YA NO APARECE en ningun lado del codigo real.

Uso:
    python scripts/audit_skills_symbols.py                        # todas las skills
    python scripts/audit_skills_symbols.py Skills/dashboard-visual  # una sola (carpeta o .md)

Correr al final de cualquier cambio que borre o renombre funciones, archivos
u hojas -- ver AGENTS.md, seccion "Cierre de una tarea". Salida siempre exit 0
(es un reporte para revisar a mano, no un gate de CI).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "Skills"

EXCLUDE_DIR_NAMES = {
    ".git", ".venv", "node_modules", "__pycache__", "dashboards",
    ".pytest_cache", "dist", "build", ".next", "Skills",
}
CODE_SUFFIXES = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".sql", ".ps1", ".sh",
}

FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
IDENTIFIER_RE = re.compile(r"^_*[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
FILEPATH_RE = re.compile(r"^[\w./-]+\.(py|jsx?|tsx?|sql|json|md|ya?ml|ps1|sh)$")


def _candidatos_de_texto(texto: str) -> list[str]:
    sin_fences = FENCE_RE.sub("", texto)
    return INLINE_CODE_RE.findall(sin_fences)


def _es_candidato_relevante(span: str) -> tuple[str, str] | None:
    """(tipo, valor_normalizado) si vale la pena chequear este span, si no None."""
    span = span.strip()
    if not span or " " in span or any(c in span for c in "{}<>\"'$#*"):
        return None
    parte_archivo, _, parte_simbolo = span.partition("::")
    if FILEPATH_RE.match(parte_archivo) and "/" in parte_archivo:
        return ("archivo", span)
    base = span[:-2] if span.endswith("()") else span
    if not IDENTIFIER_RE.match(base):
        return None
    # Reducir ruido: exigir snake_case, dotted, o CamelCase -- descarta
    # palabras sueltas en minuscula/mayuscula (prosa, nombres de hoja).
    tiene_guion_bajo = "_" in base
    tiene_punto = "." in base
    tiene_mayuscula_interna = any(c.isupper() for c in base[1:])
    if tiene_guion_bajo or tiene_punto or tiene_mayuscula_interna:
        return ("simbolo", base)
    return None


def _cargar_corpus_codigo() -> str:
    """Concatena todo el codigo real del repo (no Markdown, no Skills/) para
    chequear existencia. Incluye tests a proposito -- un simbolo que solo
    sobrevive en un test todavia cuenta como "existe"."""
    partes = []
    for path in REPO_ROOT.rglob("*"):
        if path.is_dir() or path.suffix not in CODE_SUFFIXES:
            continue
        if any(parte in EXCLUDE_DIR_NAMES for parte in path.parts):
            continue
        try:
            partes.append(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return "\n".join(partes)


def _skill_files(objetivo: str | None) -> list[Path]:
    if objetivo:
        p = Path(objetivo).resolve()
        if p.is_dir():
            return sorted(p.rglob("SKILL.md"))
        return [p]
    return sorted(SKILLS_DIR.rglob("SKILL.md"))


def main() -> int:
    objetivo = sys.argv[1] if len(sys.argv) > 1 else None
    archivos = _skill_files(objetivo)
    if not archivos:
        print(f"No encontre ningun SKILL.md para: {objetivo!r}")
        return 0

    print("Armando el corpus de codigo real (puede tardar unos segundos)...")
    corpus = _cargar_corpus_codigo()

    total_sospechosos = 0
    for skill_path in archivos:
        texto = skill_path.read_text(encoding="utf-8", errors="ignore")
        candidatos = {}
        for span in _candidatos_de_texto(texto):
            resultado = _es_candidato_relevante(span)
            if resultado:
                tipo, valor = resultado
                candidatos.setdefault((tipo, valor), span)

        sospechosos = []
        for (tipo, valor), span_original in sorted(candidatos.items()):
            if tipo == "archivo":
                ruta = valor.split("::")[0]
                # Varias skills documentan rutas relativas a un subdirectorio
                # (ej. webapp/frontend/) sin repetir el prefijo -- probar los
                # prefijos conocidos antes de marcarlo como inexistente.
                existe = (REPO_ROOT / ruta).exists() or any(
                    (REPO_ROOT / prefijo / ruta).exists()
                    for prefijo in ("webapp/frontend", "webapp/backend", "webapp")
                )
                if not existe:
                    sospechosos.append(f"  archivo no existe: `{span_original}`")
            else:
                if valor not in corpus:
                    sospechosos.append(f"  simbolo sin match en el codigo: `{span_original}`")

        if sospechosos:
            total_sospechosos += len(sospechosos)
            rel = skill_path.relative_to(REPO_ROOT)
            print(f"\n{rel}")
            for linea in sospechosos:
                print(linea)

    print(f"\n{total_sospechosos} referencias sospechosas en {len(archivos)} skill(s).")
    if total_sospechosos:
        print(
            "Revisar a mano cada una -- puede ser doc-rot real (corregir) o un "
            "falso positivo (nombre generico, ejemplo textual, etc.)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
