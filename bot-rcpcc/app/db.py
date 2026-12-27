"""Persistência simples em SQLite: histórico da conversa + ficha do lead."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .config import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        Path(settings().db_path).parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(settings().db_path, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversas (
                contact_id TEXT PRIMARY KEY,
                mensagens TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'triagem',
                pausado_ate REAL NOT NULL DEFAULT 0,
                ultimo_contato REAL NOT NULL DEFAULT 0,
                followups INTEGER NOT NULL DEFAULT 0,
                ticket_id TEXT,
                responde_audio INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS leads (
                contact_id TEXT PRIMARY KEY,
                dados TEXT NOT NULL DEFAULT '{}',
                score INTEGER,
                classificacao TEXT,
                atualizado REAL
            );
            CREATE TABLE IF NOT EXISTS enviados (id TEXT PRIMARY KEY, em REAL);
            CREATE TABLE IF NOT EXISTS processados (id TEXT PRIMARY KEY, em REAL);
            CREATE TABLE IF NOT EXISTS kv (chave TEXT PRIMARY KEY, valor TEXT);
            """
        )
        cols = {r[1] for r in _conn.execute("PRAGMA table_info(conversas)")}
        for col, ddl in (("fluxo", "TEXT"), ("origem", "TEXT"), ("service_id", "TEXT"),
                         ("reuniao_inicio", "REAL"), ("reuniao_avisos", "INTEGER DEFAULT 0"),
                         ("followup_em", "REAL DEFAULT 0"), ("aguardando_desde", "REAL DEFAULT 0")):
            if col not in cols:
                _conn.execute(f"ALTER TABLE conversas ADD COLUMN {col} {ddl}")
        _conn.commit()
    return _conn


def get_conversa(contact_id: str) -> dict:
    with _lock:
        row = conn().execute("SELECT * FROM conversas WHERE contact_id=?", (contact_id,)).fetchone()
        if row is None:
            conn().execute("INSERT INTO conversas(contact_id) VALUES (?)", (contact_id,))
            conn().commit()
            return {"contact_id": contact_id, "mensagens": [], "status": "triagem", "pausado_ate": 0,
                    "ultimo_contato": 0, "followups": 0, "ticket_id": None, "responde_audio": 0,
                    "fluxo": None, "origem": None, "service_id": None}
        d = dict(row)
        d["mensagens"] = json.loads(d["mensagens"])
        return d


def status_conversa(contact_id: str) -> str | None:
    """Status da conversa sem criar registro (None se a Dani nunca falou com o contato)."""
    with _lock:
        row = conn().execute("SELECT status FROM conversas WHERE contact_id=?", (contact_id,)).fetchone()
    return row["status"] if row else None


def salvar_conversa(contact_id: str, **campos) -> None:
    if "mensagens" in campos:
        campos["mensagens"] = json.dumps(campos["mensagens"], ensure_ascii=False)
    sets = ", ".join(f"{k}=?" for k in campos)
    with _lock:
        conn().execute(f"UPDATE conversas SET {sets} WHERE contact_id=?", (*campos.values(), contact_id))
        conn().commit()


def get_lead(contact_id: str) -> dict:
    with _lock:
        row = conn().execute("SELECT dados FROM leads WHERE contact_id=?", (contact_id,)).fetchone()
    return json.loads(row["dados"]) if row else {}


def salvar_lead(contact_id: str, dados: dict, score: int | None, classificacao: str | None) -> None:
    with _lock:
        conn().execute(
            "INSERT INTO leads(contact_id, dados, score, classificacao, atualizado) VALUES (?,?,?,?,?) "
            "ON CONFLICT(contact_id) DO UPDATE SET dados=excluded.dados, score=excluded.score, "
            "classificacao=excluded.classificacao, atualizado=excluded.atualizado",
            (contact_id, json.dumps(dados, ensure_ascii=False), score, classificacao, time.time()),
        )
        conn().commit()


def marcar(tabela: str, msg_id: str) -> bool:
    """Registra um id; devolve False se já existia (deduplicação de webhook)."""
    with _lock:
        try:
            conn().execute(f"INSERT INTO {tabela}(id, em) VALUES (?, ?)", (msg_id, time.time()))
            conn().commit()
            return True
        except sqlite3.IntegrityError:
            return False


def existe(tabela: str, msg_id: str) -> bool:
    with _lock:
        return conn().execute(f"SELECT 1 FROM {tabela} WHERE id=?", (msg_id,)).fetchone() is not None


def conversas_paradas(status: tuple[str, ...], antes_de: float) -> list[dict]:
    """Conversas da Dani sem movimento desde `antes_de` (para tirar da fila do Digisac)."""
    marcas = ",".join("?" * len(status))
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, status, fluxo, ultimo_contato, service_id, reuniao_inicio FROM conversas "
            f"WHERE status IN ({marcas}) AND ultimo_contato > 0 AND ultimo_contato < ? AND pausado_ate < ?",
            (*status, antes_de, time.time()),
        ).fetchall()
    return [dict(r) for r in rows]


def transferidas_sem_resposta(antes_de: float) -> list[dict]:
    """A Dani passou para a equipe (status humano) e ninguém da equipe escreveu depois (quando a equipe escreve, o
    webhook marca followups no máximo; na transferência da Dani fica 0)."""
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, ultimo_contato FROM conversas WHERE status='humano' AND followups=0 "
            "AND ultimo_contato > 0 AND ultimo_contato < ?", (antes_de,)).fetchall()
    return [dict(r) for r in rows]


def aguardando_equipe(antes_de: float) -> list[dict]:
    """Contatos esperando resposta da equipe desde antes de `antes_de` (a Dani assume)."""
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, status, aguardando_desde FROM conversas WHERE aguardando_desde > 0 "
            "AND aguardando_desde < ?", (antes_de,)).fetchall()
    return [dict(r) for r in rows]


# Conversas de outras áreas (não RCPCC) também recebem lembretes, mas só se pararam há pouco: assim não se manda
# "conseguiu ver minha mensagem?" para quem sumiu há semanas.
JANELA_OUTROS_FLUXOS = 5 * 24 * 3600


def conversas_em_silencio(status: tuple[str, ...], max_followups: int) -> list[dict]:
    """Leads RCPCC cuja última mensagem foi da Dani, sem humano no ticket e com follow-up pendente."""
    agora = time.time()
    marcas = ",".join("?" * len(status))
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, status, fluxo, followups, ultimo_contato, followup_em, service_id FROM conversas "
            f"WHERE status IN ({marcas}) AND (fluxo='rcpcc' OR ultimo_contato > ?) AND followups < ? "
            "AND ultimo_contato > 0 AND pausado_ate < ?",
            (*status, agora - JANELA_OUTROS_FLUXOS, max_followups, agora),
        ).fetchall()
    return [dict(r) for r in rows]


def conversas_com_regua_acabada(status: tuple[str, ...], total: int) -> list[dict]:
    """Leads cuja régua de lembretes já acabou (followups >= total) mas a conversa continua em aberto."""
    agora = time.time()
    marcas = ",".join("?" * len(status))
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, status, fluxo, followups, ultimo_contato, followup_em, service_id FROM conversas "
            f"WHERE status IN ({marcas}) AND (fluxo='rcpcc' OR ultimo_contato > ?) AND followups >= ? "
            "AND ultimo_contato > 0 AND pausado_ate < ? AND followup_em < ?",
            (*status, agora - JANELA_OUTROS_FLUXOS, total, agora, agora - 3600),
        ).fetchall()
    return [dict(r) for r in rows]


def kv_get(chave: str) -> str | None:
    with _lock:
        row = conn().execute("SELECT valor FROM kv WHERE chave=?", (chave,)).fetchone()
    return row[0] if row else None


def kv_set(chave: str, valor: str) -> None:
    with _lock:
        conn().execute("INSERT INTO kv(chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                       (chave, valor))
        conn().commit()


def apagar_contato(contact_id: str) -> None:
    """Zera conversa e ficha de um contato (usado em testes com números da equipe)."""
    with _lock:
        conn().execute("DELETE FROM conversas WHERE contact_id=?", (contact_id,))
        conn().execute("DELETE FROM leads WHERE contact_id=?", (contact_id,))
        conn().commit()


def listar_conversas() -> list[dict]:
    with _lock:
        rows = conn().execute("SELECT contact_id, status, fluxo, origem, ultimo_contato FROM conversas").fetchall()
    return [dict(r) for r in rows]


def listar_leads() -> list[dict]:
    with _lock:
        rows = conn().execute(
            "SELECT l.contact_id, l.dados, l.score, l.classificacao, l.atualizado, c.status, c.fluxo, c.origem "
            "FROM leads l LEFT JOIN conversas c USING(contact_id) ORDER BY l.atualizado DESC"
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["dados"] = json.loads(d["dados"])
        out.append(d)
    return out


def reunioes_proximas(horas: float = 3) -> list[dict]:
    """Reuniões que começam nas próximas `horas` (ou começaram há até 15 min) e ainda têm aviso pendente."""
    agora = time.time()
    with _lock:
        rows = conn().execute(
            "SELECT contact_id, service_id, reuniao_inicio, reuniao_avisos FROM conversas "
            "WHERE reuniao_inicio IS NOT NULL AND reuniao_avisos < 2 AND reuniao_inicio BETWEEN ? AND ?",
            (agora - 900, agora + horas * 3600),
        ).fetchall()
    return [dict(r) for r in rows]
