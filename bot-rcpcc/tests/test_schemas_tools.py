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


def test_limite_de_campos_anulaveis_em_strict():
    n = 0
    for t in TOOLS:
        if t.get("strict"):
            for v in t["input_schema"]["properties"].values():
                if isinstance(v.get("type"), list) or "anyOf" in v:
                    n += 1
    assert n <= 16, f"{n} campos anuláveis em ferramentas strict (limite da API: 16)"


def test_historico_sem_thinking_antigo():
    from app.agent import _sem_thinking
    h = [{"role": "user", "content": [{"type": "text", "text": "oi"}]},
         {"role": "assistant", "content": [{"type": "thinking", "thinking": "x", "signature": "s"},
                                            {"type": "text", "text": "olá"}]}]
    out = _sem_thinking(h)
    assert out[1]["content"] == [{"type": "text", "text": "olá"}]
    assert h[1]["content"][0]["type"] == "thinking"  # não altera o original
