from app.agent import TOOLS


def _percorrer(schema, caminho="") :
    if isinstance(schema, dict):
        tipo = schema.get("type")
        if "enum" in schema and isinstance(tipo, list):
            raise AssertionError(f"{caminho}: enum com tipo múltiplo {tipo} é recusado pela API em modo strict")
        for k, v in schema.items():
            _percorrer(v, f"{caminho}.{k}")
    elif isinstance(schema, list):
        for i, v in enumerate(schema):
            _percorrer(v, f"{caminho}[{i}]")


def test_tools_sem_enum_com_tipo_multiplo():
    for t in TOOLS:
        _percorrer(t.get("input_schema", {}), t["name"])
