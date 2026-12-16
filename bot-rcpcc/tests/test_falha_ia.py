"""IA fora do ar (créditos da Anthropic acabaram): ninguém fica no vácuo e a Dani responde quando a IA voltar."""
import asyncio


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "f.db"))
    monkeypatch.setenv("ADVOGADO_WHATSAPP", "5512900000000")
    from app import config, db, digisac, main
    config.settings.cache_clear(); db._conn = None
    enviados, avisos = [], []

    async def texto(cid, t, sid=None): enviados.append((cid, t)); return {}
    async def aviso(n, t): avisos.append(t); return {}
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "enviar_texto_numero", aviso)
    return db, main, enviados, avisos


class SemCredito(Exception):
    pass


def test_sem_credito_segura_o_contato_avisa_o_advogado_e_responde_depois(tmp_path, monkeypatch):
    db, main, enviados, avisos = _setup(tmp_path, monkeypatch)
    chamadas = []
    estado = {"ia": False}

    async def atender(cid, msgs, nota_extra=None):
        chamadas.append((cid, [m["id"] for m in msgs], nota_extra))
        if not estado["ia"]:
            raise SemCredito("Error code: 400 - Your credit balance is too low to access the Anthropic API.")
    monkeypatch.setattr(main, "_atender", atender)
    db.get_conversa("a"); db.salvar_conversa("a", status="triagem", fluxo="rcpcc")
    assert asyncio.run(main._atender_seguro("a", [{"id": "m1", "type": "chat", "text": "oi"}])) is False
    assert enviados == [("a", main.SEGURANDO)]  # não fica no vácuo
    assert "créditos" in avisos[0] and "console.anthropic.com" in avisos[0]
    assert main.ia_fora() and "a" in main._ret()
    # escreveu de novo durante a falha: junta, sem repetir o "já te respondo" nem o aviso ao advogado
    asyncio.run(main._atender_seguro("a", [{"id": "m2", "type": "chat", "text": "?"}]))
    assert len(enviados) == 1 and len(avisos) == 1 and len(main._ret()["a"]["msgs"]) == 2
    main._ret_set("c", {"em": main.time.time(), "msgs": [{"id": "c1"}], "nota": None, "tentativas": 0})
    assert asyncio.run(main._rodar_retentar()) == 0 and main._ret()["a"]["tentativas"] == 1
    assert enviados[-1] == ("c", main.SEGURANDO)  # quem estava na lista também é avisado, uma vez
    asyncio.run(main._rodar_retentar())
    assert sum(e[0] == "c" for e in enviados) == 1
    main._ret_set("c", None)
    # a IA voltou: responde as duas mensagens de uma vez, pedindo desculpas pela demora
    estado["ia"] = True
    r = main._ret()
    r["a"]["em"] -= 3 * 3600
    db.kv_set("retentar", main.json.dumps(r))
    assert asyncio.run(main._rodar_retentar()) == 1
    cid, ids, nota = chamadas[-1]
    assert ids == ["m1", "m2"] and "desculpas pela demora" in nota and "3 horas" in nota
    assert not main._ret() and not main.ia_fora()
    assert "voltou a responder" in avisos[-1]
    from app import config
    config.settings.cache_clear(); db._conn = None


def test_ia_fora_pausa_lembretes_e_equipe_que_assumiu_descarta_a_pendencia(tmp_path, monkeypatch):
    import mimetypes
    db, main, enviados, avisos = _setup(tmp_path, monkeypatch)
    db.kv_set("ia_falha_em", str(main.time.time()))
    db.get_conversa("b"); db.salvar_conversa("b", status="triagem", fluxo="rcpcc", ultimo_contato=1)
    assert asyncio.run(main._rodar_followups(tmp_path, mimetypes)) == 0 and not enviados
    main._ret_set("b", {"em": main.time.time(), "msgs": [{"id": "x"}], "nota": None, "tentativas": 0})
    db.salvar_conversa("b", status="humano")  # a equipe respondeu durante a falha
    assert asyncio.run(main._rodar_retentar()) == 0 and not main._ret()
    from app import config
    config.settings.cache_clear(); db._conn = None


def test_queda_longa_da_ia_nao_descarta_ninguem_e_erro_de_um_contato_nao_trava_os_outros(tmp_path, monkeypatch):
    db, main, enviados, avisos = _setup(tmp_path, monkeypatch)
    atendidos = []

    async def atender(cid, msgs, nota_extra=None):
        if cid == "quebrado":
            raise ValueError("erro só deste contato")
        atendidos.append(cid)
    monkeypatch.setattr(main, "_atender", atender)
    agora = main.time.time()
    for cid, grave, em in (("quebrado", False, agora - 7200), ("longo", True, agora - 3600)):
        db.get_conversa(cid); db.salvar_conversa(cid, status="triagem")
        main._ret_set(cid, {"em": em, "msgs": [{"id": cid}], "nota": None, "tentativas": 80, "grave": grave})
    main._ret_set("quebrado", {**main._ret()["quebrado"], "tentativas": 5})
    assert asyncio.run(main._rodar_retentar()) == 1 and atendidos == ["longo"]  # 80 tentativas na queda: atende
    assert main._ret()["quebrado"]["tentativas"] == 6
    from app import config
    config.settings.cache_clear(); db._conn = None
