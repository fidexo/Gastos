"""
tests/test_deshacer_cobertura_tipos.py — guardrail estructural para
services/undo.py::_revertir_cambio.

Bug real ya ocurrido (ver Skills/deshacer-sistema/SKILL.md): MAILS_BNA no
tenía botones ni rama en _revertir_cambio -- un tipo de cambio push_cambio()
sin rama de undo correspondiente se detectó recién por revisión manual.
En vez de confiar en volver a mirar a mano cada vez que se agrega un
push_cambio nuevo, este test escanea el repo (AST, no regex frágil) y
falla si algún "tipo" que push_cambio() registra en algún lado no tiene
una rama `ultimo["tipo"] == "..."` en _revertir_cambio -- cierra la CLASE
de bug, no un caso puntual.

Movido de handlers/deshacer.py a services/undo.py (20-oct-26, reducción
del bot a único avisador de consumos) -- push_cambio() solo se llama
desde la webapp (webapp/backend), el bot nunca escribió nada.

Correr: pytest tests/ -v
"""
import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# Directorio real donde se llama a push_cambio() (webapp) -- services/
# cambios.py define push_cambio, no lo llama a sí mismo.
DIRS_A_ESCANEAR = ["webapp/backend"]


def _tipos_registrados_por_push_cambio() -> dict[str, list[str]]:
    """{tipo: [archivo:linea, ...]} de cada push_cambio({"tipo": "...", ...})
    encontrado -- guarda la ubicación para un mensaje de error útil."""
    ubicaciones: dict[str, list[str]] = {}
    for carpeta in DIRS_A_ESCANEAR:
        for archivo in (RAIZ / carpeta).rglob("*.py"):
            arbol = ast.parse(archivo.read_text(encoding="utf-8"), filename=str(archivo))
            for nodo in ast.walk(arbol):
                if not isinstance(nodo, ast.Call):
                    continue
                nombre_func = nodo.func.id if isinstance(nodo.func, ast.Name) else (
                    nodo.func.attr if isinstance(nodo.func, ast.Attribute) else None)
                if nombre_func != "push_cambio":
                    continue
                dict_arg = next((a for a in nodo.args if isinstance(a, ast.Dict)), None)
                if dict_arg is None:
                    continue
                for clave, valor in zip(dict_arg.keys, dict_arg.values):
                    if (isinstance(clave, ast.Constant) and clave.value == "tipo"
                            and isinstance(valor, ast.Constant) and isinstance(valor.value, str)):
                        ubicaciones.setdefault(valor.value, []).append(
                            f"{archivo.relative_to(RAIZ)}:{nodo.lineno}")
    return ubicaciones


def _tipos_con_rama_de_undo() -> set[str]:
    """Tipos que _revertir_cambio (services/undo.py) sabe revertir --
    busca comparaciones literales `ultimo["tipo"] == "valor"`."""
    archivo = RAIZ / "services" / "undo.py"
    arbol = ast.parse(archivo.read_text(encoding="utf-8"), filename=str(archivo))
    tipos = set()
    for nodo in ast.walk(arbol):
        if not isinstance(nodo, ast.Compare) or len(nodo.ops) != 1 or not isinstance(nodo.ops[0], ast.Eq):
            continue
        izq, der = nodo.left, nodo.comparators[0]
        es_ultimo_tipo = (
            isinstance(izq, ast.Subscript) and isinstance(izq.value, ast.Name) and izq.value.id == "ultimo"
            and isinstance(izq.slice, ast.Constant) and izq.slice.value == "tipo"
        )
        if es_ultimo_tipo and isinstance(der, ast.Constant) and isinstance(der.value, str):
            tipos.add(der.value)
    return tipos


def test_todo_tipo_de_push_cambio_tiene_rama_de_undo():
    registrados = _tipos_registrados_por_push_cambio()
    con_rama = _tipos_con_rama_de_undo()

    assert registrados, "no encontré ningún push_cambio en el repo -- el escaneo AST se rompió, revisar antes de confiar en este test"
    assert con_rama, "no encontré ninguna rama tipo=='...' en _revertir_cambio -- el escaneo AST se rompió, revisar antes de confiar en este test"

    faltantes = set(registrados) - con_rama
    detalle = "\n".join(f"  '{tipo}' -- registrado en: {', '.join(registrados[tipo])}" for tipo in sorted(faltantes))
    assert not faltantes, (
        f"push_cambio() registra {len(faltantes)} tipo(s) sin rama de undo en "
        f"services/undo.py::_revertir_cambio (mismo bug real que MAILS_BNA, "
        f"ver Skills/deshacer-sistema):\n{detalle}"
    )
