import json
from datetime import date

from conftest import FakeClient, mensagem, texto, usage

from orquestrador import config, processar
from orquestrador.roteador import Roteamento, Tarefa

HOJE = date(2026, 12, 5)


def _rt(*tarefas, frente="juridico"):
    return Roteamento(
        frente=frente,
        resumo="Demanda de teste",
        prioridade="P1",
        tarefas=list(tarefas),
        informacoes_faltantes=["cópia do contrato"],
        exige_revisao_humana=False,
        justificativa="teste",
    )


async def test_um_especialista_sem_consolidacao():
    rt = _rt(Tarefa(agente="jur_operacao", etapa=1, instrucao="conte o prazo"))
    client = FakeClient(rt, lambda quem, kw: mensagem(texto(f"resposta de {quem}")))

    ex = await processar("intimação para contestar", client=client, hoje=HOJE)

    assert ex.resposta_final == "resposta de jur_operacao"
    assert ex.consolidado is False
    assert len(client.messages_fake.parse_calls) == 1
    assert [q for q, _ in client.messages_fake.stream_calls] == ["jur_operacao"]
    assert ex.roteamento.exige_revisao_humana is True  # jurídico força revisão
    assert "Revisão humana obrigatória" in ex.markdown()


async def test_parametros_da_api_em_todas_as_chamadas():
    rt = _rt(Tarefa(agente="jur_jurisprudencia", etapa=1, instrucao="pesquise"))
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("ok")))
    await processar("x", client=client, hoje=HOJE)

    parse = client.messages_fake.parse_calls[0]
    assert parse["model"] == config.MODELO
    assert parse["fallbacks"] == "default" and parse["betas"] == config.BETAS
    assert parse["output_config"] == {"effort": "low"}
    assert parse["system"][0]["cache_control"] == {"type": "ephemeral"}

    _, kw = client.messages_fake.stream_calls[0]
    assert kw["model"] == config.MODELO
    assert kw["fallbacks"] == "default" and kw["betas"] == config.BETAS
    assert kw["output_config"] == {"effort": "high"}
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["tools"][0]["type"] == "web_search_20260318"
    assert "Data de hoje: 2026-12-05" in kw["messages"][0]["content"]
    assert "Data de hoje" not in kw["system"][0]["text"]


async def test_duas_etapas_passa_resultado_adiante_e_coleta_fontes():
    rt = _rt(
        Tarefa(agente="jur_jurisprudencia", etapa=1, instrucao="pesquise dano moral"),
        Tarefa(agente="jur_consumidor", etapa=2, instrucao="redija a inicial"),
    )

    def responder(quem, kw):
        if quem == "jur_jurisprudencia":
            return mensagem(texto("Precedente X", url="https://stj.jus.br/x"), u=usage(buscas=3))
        return mensagem(texto("MINUTA DA INICIAL"))

    client = FakeClient(rt, responder)
    ex = await processar("cobrança indevida", client=client, hoje=HOJE)

    chamadas = client.messages_fake.stream_calls
    assert [q for q, _ in chamadas] == ["jur_jurisprudencia", "jur_consumidor"]
    conteudo_etapa2 = chamadas[1][1]["messages"][0]["content"]
    assert 'agente="jur_jurisprudencia"' in conteudo_etapa2 and "Precedente X" in conteudo_etapa2

    assert ex.resposta_final == "MINUTA DA INICIAL"
    assert ex.consolidado is False
    md = ex.markdown()
    assert "https://stj.jus.br/x" in md  # fonte da etapa 1
    assert "Pesquisa de Jurisprudência, etapa 1" in md  # anexo
    assert ex.consumo_total().buscas_web == 3


async def test_especialistas_paralelos_sao_consolidados():
    rt = _rt(
        Tarefa(agente="hotel_revenue", etapa=1, instrucao="grade"),
        Tarefa(agente="hotel_mkt", etapa=1, instrucao="campanha"),
        frente="hotel",
    )
    client = FakeClient(rt, lambda quem, kw: mensagem(texto(f"[{quem}]")))
    ex = await processar("baixa ocupação no meio da semana", client=client, hoje=HOJE)

    quem = [q for q, _ in client.messages_fake.stream_calls]
    assert sorted(quem[:2]) == ["hotel_mkt", "hotel_revenue"]
    assert quem[2] == "consolidador"
    consolidador_kw = client.messages_fake.stream_calls[2][1]
    assert "[hotel_revenue]" in consolidador_kw["messages"][0]["content"]
    assert ex.consolidado is True
    assert ex.resposta_final == "[consolidador]"


async def test_pause_turn_retoma_com_container():
    rt = _rt(Tarefa(agente="jur_jurisprudencia", etapa=1, instrucao="pesquise"))
    respostas = iter(
        [
            mensagem(texto("parte 1 "), stop_reason="pause_turn", container_id="cont_1"),
            mensagem(texto("parte 2")),
        ]
    )
    client = FakeClient(rt, lambda quem, kw: next(respostas))
    ex = await processar("x", client=client, hoje=HOJE)

    chamadas = client.messages_fake.stream_calls
    assert len(chamadas) == 2
    segunda = chamadas[1][1]
    assert segunda["container"] == "cont_1"
    assert segunda["messages"][-1]["role"] == "assistant"
    assert ex.resultados[0].status == "ok"
    assert ex.resposta_final == "parte 1 parte 2"


async def test_recusa_vira_aviso_sem_texto_parcial():
    rt = _rt(Tarefa(agente="jur_consumidor", etapa=1, instrucao="x"))
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("parcial"), stop_reason="refusal"))
    ex = await processar("x", client=client, hoje=HOJE)

    assert ex.resultados[0].status == "recusado"
    assert ex.resultados[0].texto == ""
    assert any("recusou" in a for a in ex.avisos)
    assert "Nenhum especialista concluiu" in ex.resposta_final


async def test_fallback_descarta_texto_do_modelo_que_recusou():
    from types import SimpleNamespace

    rt = _rt(Tarefa(agente="jur_consumidor", etapa=1, instrucao="x"))
    fallback = SimpleNamespace(type="fallback")
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("parcial do primeiro "), fallback, texto("resposta completa")))
    ex = await processar("x", client=client, hoje=HOJE)
    assert ex.resposta_final == "resposta completa"


async def test_truncado_mantem_texto_e_avisa():
    rt = _rt(Tarefa(agente="hotel_cfo", etapa=1, instrucao="x"), frente="hotel")
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("DRE parcial"), stop_reason="max_tokens"))
    ex = await processar("x", client=client, hoje=HOJE)
    assert ex.resultados[0].status == "truncado"
    assert ex.resposta_final == "DRE parcial"
    assert any("cortada" in a for a in ex.avisos)


async def test_fora_de_escopo_e_so_rotear_nao_executam_especialistas():
    rt = _rt(frente="fora_de_escopo")
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("não deveria")))
    ex = await processar("receita de bolo", client=client, hoje=HOJE)
    assert client.messages_fake.stream_calls == []
    assert "fora do escopo" in ex.resposta_final

    rt2 = _rt(Tarefa(agente="jur_operacao", etapa=1, instrucao="conte"))
    client2 = FakeClient(rt2, lambda quem, kw: mensagem(texto("não deveria")))
    ex2 = await processar("prazo", client=client2, so_rotear=True, hoje=HOJE)
    assert client2.messages_fake.stream_calls == []
    assert "jur_operacao" in ex2.resposta_final


async def test_agente_forcado_pula_o_roteador():
    client = FakeClient(None, lambda quem, kw: mensagem(texto("ok")))
    ex = await processar("x", client=client, agente="hotel_coo", hoje=HOJE)
    assert client.messages_fake.parse_calls == []
    assert ex.resposta_final == "ok"


async def test_auditoria_grava_log_e_saida(pastas_temporarias, monkeypatch):
    monkeypatch.setattr(config, "LOGAR_DEMANDA", False)
    rt = _rt(Tarefa(agente="jur_operacao", etapa=1, instrucao="x"))
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("ok"), u=usage(entrada=1000, saida=500)))
    ex = await processar("dados do cliente Fulano", client=client, hoje=HOJE)

    linhas = (pastas_temporarias / "logs" / "execucoes.jsonl").read_text(encoding="utf-8").splitlines()
    registro = json.loads(linhas[-1])
    assert registro["id"] == ex.id
    assert registro["demanda"] == "[omitida]"
    assert registro["resultados"][0]["status"] == "ok"
    assert registro["consumo_total"]["custo_usd"] > 0
    saida = pastas_temporarias / "saidas"
    (arquivo,) = list(saida.glob("*.md"))
    assert "ok" in arquivo.read_text(encoding="utf-8")


async def test_sem_registro_nao_grava(pastas_temporarias):
    rt = _rt(Tarefa(agente="jur_operacao", etapa=1, instrucao="x"))
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("ok")))
    await processar("x", client=client, hoje=HOJE, registrar=False)
    assert not (pastas_temporarias / "logs").exists()
