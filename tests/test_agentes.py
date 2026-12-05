from orquestrador import agentes, config


def test_todo_agente_tem_persona_e_regras():
    for agente in agentes.AGENTES.values():
        assert (config.PASTA_AGENTES / f"{agente.id}.md").exists(), agente.id
        assert agentes.persona(agente).startswith("# Papel:"), agente.id
    for frente in ("hotel", "juridico"):
        assert agentes.regras_da_frente(frente)
    assert "Próximas ações" in agentes.regras_comuns()


def test_catalogo_lista_todos_os_agentes_em_ordem_estavel():
    cat = agentes.catalogo()
    for agente_id in agentes.ids():
        assert f"`{agente_id}`" in cat
    assert cat == agentes.catalogo()
    assert list(agentes.ids()) == sorted(agentes.AGENTES)


def test_system_prompt_e_estavel_para_o_cache():
    # Nada volátil (data, id) pode entrar no system prompt: quebraria o cache.
    for agente in agentes.AGENTES.values():
        a, b = agentes.system_prompt(agente), agentes.system_prompt(agente)
        assert a == b
        assert "Data de hoje" not in a


def test_frente_recebe_o_contexto_certo():
    juridico = agentes.system_prompt(agentes.AGENTES["jur_consumidor"])
    hotel = agentes.system_prompt(agentes.AGENTES["hotel_cfo"])
    assert "Escritório de advocacia" in juridico and "anti-alucinação" in juridico
    assert "## Hotel" in hotel and "RevPAR" in hotel
    assert "## Hotel" not in juridico


def test_contexto_privado_e_somado(tmp_path, monkeypatch):
    (tmp_path / "privado").mkdir()
    (tmp_path / "hotel.md").write_text("público", encoding="utf-8")
    (tmp_path / "privado" / "hotel.md").write_text("ADR real R$ 512", encoding="utf-8")
    monkeypatch.setattr(config, "PASTA_CONTEXTO", tmp_path)
    ctx = agentes.contexto_negocio("hotel")
    assert "público" in ctx and "ADR real R$ 512" in ctx


def test_busca_web_so_em_fontes_restritas():
    for agente in agentes.AGENTES.values():
        ferramentas = agente.ferramentas()
        if agente.id in ("jur_jurisprudencia", "jur_bancario"):
            (busca,) = ferramentas
            assert busca["type"] == "web_search_20260318"
            assert busca["allowed_domains"] and busca["max_uses"] > 0
            assert all("." in d and "/" not in d for d in busca["allowed_domains"])
            assert len(busca["allowed_domains"]) <= 64
        else:
            assert ferramentas == [], agente.id
