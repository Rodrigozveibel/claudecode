from datetime import date

import pytest

from orquestrador import agentes, config
from orquestrador.roteador import (
    Roteamento,
    Tarefa,
    mensagem_usuario,
    normalizar,
    roteamento_forcado,
    system_roteador,
)


def _rt(*tarefas, revisao=False, frente="juridico"):
    return Roteamento(
        frente=frente,
        resumo="x",
        prioridade="P2",
        tarefas=list(tarefas),
        informacoes_faltantes=[],
        exige_revisao_humana=revisao,
        justificativa="y",
    )


def test_schema_restringe_agente_ao_catalogo():
    schema = Roteamento.model_json_schema()
    enum = schema["$defs"]["Tarefa"]["properties"]["agente"]["enum"]
    assert sorted(enum) == sorted(agentes.ids())


def test_schema_aceito_pelo_transformador_do_sdk():
    from anthropic.lib._parse._transform import transform_schema

    transformado = transform_schema(Roteamento)
    tarefa = transformado["$defs"]["Tarefa"]
    assert tarefa["additionalProperties"] is False
    assert set(tarefa["required"]) == {"agente", "etapa", "instrucao"}


def test_system_do_roteador_e_estavel_e_sem_data():
    s = system_roteador()
    assert s == system_roteador()
    assert date.today().isoformat() not in s
    for agente_id in agentes.ids():
        assert agente_id in s


def test_mensagem_traz_data_e_isola_a_demanda():
    m = mensagem_usuario("  quero X  ", hoje=date(2026, 12, 5))
    assert "Data de hoje: 2026-12-05" in m
    assert "<demanda>\nquero X\n</demanda>" in m


def test_normalizar_remove_duplicata_e_forca_revisao_juridica():
    rt = _rt(
        Tarefa(agente="jur_consumidor", etapa=1, instrucao="a"),
        Tarefa(agente="jur_consumidor", etapa=1, instrucao="b"),
    )
    novo, avisos = normalizar(rt)
    assert len(novo.tarefas) == 1
    assert novo.exige_revisao_humana is True
    assert any("duplicada" in a for a in avisos)


def test_normalizar_sem_etapa_1_promove_tudo():
    rt = _rt(Tarefa(agente="hotel_mkt", etapa=2, instrucao="a"), frente="hotel")
    novo, _ = normalizar(rt)
    assert [t.etapa for t in novo.tarefas] == [1]
    assert novo.exige_revisao_humana is False


def test_normalizar_limita_quantidade(monkeypatch):
    monkeypatch.setattr(config, "MAX_TAREFAS", 2)
    rt = _rt(
        Tarefa(agente="hotel_mkt", etapa=2, instrucao="a"),
        Tarefa(agente="hotel_cfo", etapa=1, instrucao="b"),
        Tarefa(agente="hotel_coo", etapa=1, instrucao="c"),
        frente="hotel",
    )
    novo, avisos = normalizar(rt)
    assert [t.agente for t in novo.tarefas] == ["hotel_cfo", "hotel_coo"]
    assert any("limitado" in a for a in avisos)


def test_roteamento_forcado():
    rt = roteamento_forcado("jur_operacao", "contar prazo")
    assert rt.tarefas[0].agente == "jur_operacao"
    assert rt.exige_revisao_humana is True
    with pytest.raises(KeyError):
        roteamento_forcado("nao_existe", "x")
