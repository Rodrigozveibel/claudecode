"""Materiais para os leads: o advogado manda pelo WhatsApp, a Dani guarda no servidor (fora do GitHub) e usa."""
import asyncio
import json
import time
from datetime import datetime, timezone

from app import agent, comandos, config, db, digisac, materiais


def _cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "m.db"))
    config.settings.cache_clear(); db._conn = None


def _iso(seg_atras: float) -> str:
    return datetime.fromtimestamp(time.time() - seg_atras, timezone.utc).isoformat().replace("+00:00", "Z")


def test_guardar_listar_apagar(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    assert materiais.pasta() == tmp_path / "materiais"
    for _ in range(3):
        assert materiais.guardar("decisao", b"%PDF-1", "application/pdf")["ok"]
    cheio = materiais.guardar("decisao", b"%PDF-1", "application/pdf")
    assert not cheio["ok"] and "máximo" in cheio["erro"]
    assert not materiais.guardar("decisao", b"x", "application/zip")["ok"]
    assert [f.name for f in materiais.listar("decisao")] == ["decisao-1.pdf", "decisao-2.pdf", "decisao-3.pdf"]
    assert materiais.apagar("decisao", 2) == ["decisao-2.pdf"]
    assert materiais.guardar("decisao", b"\xff\xd8", "image/jpeg")["arquivo"] == "decisao-2.jpg"  # reaproveita o 2
    assert materiais.apagar("decisao") == ["decisao-1.pdf", "decisao-2.jpg", "decisao-3.pdf"]
    assert materiais.resumo()["decisao"] == []


def test_advogado_manda_pelo_whatsapp_e_a_dani_guarda(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    db.kv_set("contato_advogado", "adv1")
    msgs = [  # do mais novo para o mais antigo, como o Digisac devolve
        {"id": "t1", "type": "chat", "text": "Dani, guarda como decisão", "isFromMe": False, "createdAt": _iso(5)},
        {"id": "f2", "type": "document", "isFromMe": False, "createdAt": _iso(20)},
        {"id": "f1", "type": "image", "isFromMe": False, "createdAt": _iso(30)},
        {"id": "eu", "type": "image", "isFromMe": True, "createdAt": _iso(40)},      # foi a Dani que mandou
        {"id": "velho", "type": "image", "isFromMe": False, "createdAt": _iso(5 * 3600)},  # de horas atrás
    ]
    arquivos = {"f1": (b"\xff\xd8foto", "image/jpeg"), "f2": (b"%PDF-1.4", "application/pdf")}

    async def listar(cid, n=10):
        assert cid == "adv1"
        return msgs

    async def baixar(m, tentativas=6): return arquivos[m["id"]]
    monkeypatch.setattr(digisac, "listar_mensagens", listar)
    monkeypatch.setattr(digisac, "baixar_arquivo", baixar)
    r = asyncio.run(comandos._guardar_material({"tipo": "decisao", "quantos": None}))
    assert r["ok"] and r["guardados"] == ["decisao-1.jpg", "decisao-2.pdf"]  # na ordem em que ele mandou
    assert (tmp_path / "materiais" / "decisao-2.pdf").read_bytes() == b"%PDF-1.4"
    again = asyncio.run(comandos._guardar_material({"tipo": "decisao", "quantos": None}))
    assert not again["ok"]  # o mesmo arquivo não é guardado duas vezes
    assert json.loads(json.dumps(asyncio.run(comandos._listar_materiais({}))))["materiais"]["decisao"] == \
        ["decisao-1.jpg", "decisao-2.pdf"]
    assert asyncio.run(comandos._apagar_material({"tipo": "decisao", "numero": 1}))["apagados"] == ["decisao-1.jpg"]


def test_dani_envia_o_material_guardado_ao_lead(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    enviados = []

    async def arquivo(cid, dados, mime, nome, sid=None, legenda=""): enviados.append((cid, nome, mime, legenda))
    monkeypatch.setattr(digisac, "enviar_arquivo", arquivo)
    ctx = agent.Contexto(contact_id="lead1", nome="Lead")
    vazio = json.loads(asyncio.run(agent.executar_tool(ctx, "enviar_material", {"tipo": "depoimentos",
                                                                               "legenda": None})))
    assert not vazio["enviado"] and enviados == []  # sem material, ela não promete
    materiais.guardar("depoimentos", b"\xff\xd8", "image/jpeg")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "enviar_material", {"tipo": "depoimentos",
                                                                           "legenda": "Veja o que dizem"})))
    assert r["enviado"] and enviados == [("lead1", "depoimentos-1.jpg", "image/jpeg", "Veja o que dizem")]
