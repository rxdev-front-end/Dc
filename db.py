"""SQLite. Nenhum await aqui dentro, então cada transação é atômica para o bot."""
from __future__ import annotations

import sqlite3

from util import agora, gerar_codigo, normalizar_codigo

ESQUEMA = """
CREATE TABLE IF NOT EXISTS config(
    guild_id INTEGER, chave TEXT, valor TEXT,
    PRIMARY KEY(guild_id, chave));
CREATE TABLE IF NOT EXISTS keys(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    code TEXT NOT NULL UNIQUE,
    reward TEXT NOT NULL CHECK(reward IN ('cargo','call')),
    role_id INTEGER,
    category_id INTEGER,
    duration INTEGER,
    expires_at INTEGER,
    max_uses INTEGER NOT NULL,
    uses_left INTEGER NOT NULL,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'ativa',
    created_by INTEGER NOT NULL,
    created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS redemptions(
    key_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    redeemed_at INTEGER NOT NULL,
    PRIMARY KEY(key_id, user_id));
CREATE TABLE IF NOT EXISTS benefits(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    key_id INTEGER,
    reward TEXT NOT NULL,
    role_id INTEGER,
    voice_id INTEGER,
    text_id INTEGER,
    expires_at INTEGER,
    active INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_benefits ON benefits(active, guild_id, user_id);
"""

PADROES = {
    "cargo_admin": "",
    "canal_logs": "",
    "categoria": "",
    "duracao_call": str(30 * 86400),
    "embed_titulo": "⭐ Seja VIP",
    "embed_descricao": "Tem uma key? Clique no botão abaixo para resgatar seu benefício VIP.",
    "embed_cor": "#F5B301",
    "embed_imagem": "",
    "embed_thumbnail": "",
    "botao_texto": "Resgatar Key",
    "botao_emoji": "🎁",
    "msg_sucesso": (
        "✅ {mencao}, key resgatada!\n\n🎁 **{recompensa}** {cargo}{canal}\n"
        "⏳ Duração: {duracao}\n📅 Expira: {expira}"
    ),
    "msg_invalida": "❌ {mencao}, essa key é inválida.",
    "msg_expirada": "⌛ {mencao}, essa key expirou em {expira}.",
    "msg_ja_resgatada": "♻️ {mencao}, você já resgatou essa key.",
    "msg_ja_vip": "⭐ {mencao}, você já é VIP ({recompensa}). Expira: {expira}.",
    "msg_renovacao": "Para renovar, resgate uma nova key depois que o benefício atual expirar.",
    "painel_canal": "",
    "painel_mensagem": "",
}


class Banco:
    def __init__(self, caminho: str):
        self.con = sqlite3.connect(caminho)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(ESQUEMA)

    def um(self, sql: str, *p):
        return self.con.execute(sql, p).fetchone()

    def todos(self, sql: str, *p):
        return self.con.execute(sql, p).fetchall()

    def rodar(self, sql: str, *p):
        with self.con:
            return self.con.execute(sql, p)

    # ---------- configuração ----------
    def cfg(self, gid: int, chave: str) -> str:
        r = self.um("SELECT valor FROM config WHERE guild_id=? AND chave=?", gid, chave)
        return r["valor"] if r else PADROES[chave]

    def cfg_id(self, gid: int, chave: str) -> int | None:
        valor = self.cfg(gid, chave)
        return int(valor) if valor else None

    def set_cfg(self, gid: int, chave: str, valor: object) -> None:
        self.rodar(
            "INSERT INTO config VALUES(?,?,?) "
            "ON CONFLICT(guild_id,chave) DO UPDATE SET valor=excluded.valor",
            gid, chave, str(valor),
        )

    # ---------- keys ----------
    def criar_keys(self, quantidade: int, *, guild_id: int, reward: str, role_id: int | None,
                   category_id: int | None, duration: int | None, expires_at: int | None,
                   usos: int, note: str | None, created_by: int) -> list[str]:
        codigos: list[str] = []
        with self.con:
            while len(codigos) < quantidade:
                codigo = gerar_codigo()
                cur = self.con.execute(
                    "INSERT INTO keys(guild_id,code,reward,role_id,category_id,duration,expires_at,"
                    "max_uses,uses_left,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(code) DO NOTHING",
                    (guild_id, codigo, reward, role_id, category_id, duration, expires_at,
                     usos, usos, note, created_by, agora()),
                )
                if cur.rowcount:
                    codigos.append(codigo)
        return codigos

    def key_por_codigo(self, gid: int, codigo: str):
        return self.um("SELECT * FROM keys WHERE guild_id=? AND code=?", gid, codigo)

    def buscar_key(self, gid: int, ref: str):
        """Aceita o ID (12 ou #12) ou o código completo."""
        ref = normalizar_codigo(ref).lstrip("#")
        if ref.isdigit() and len(ref) <= 15:
            return self.um("SELECT * FROM keys WHERE guild_id=? AND id=?", gid, int(ref))
        return self.key_por_codigo(gid, ref)

    def listar_keys(self, gid: int, so_ativas: bool, pagina: int, por_pagina: int):
        filtro, p = "guild_id=?", [gid]
        if so_ativas:
            filtro += " AND status='ativa' AND (expires_at IS NULL OR expires_at>?)"
            p.append(agora())
        total = self.um(f"SELECT COUNT(*) FROM keys WHERE {filtro}", *p)[0]
        linhas = self.todos(
            f"SELECT * FROM keys WHERE {filtro} ORDER BY id DESC LIMIT ? OFFSET ?",
            *p, por_pagina, max(pagina, 0) * max(por_pagina, 0),
        )
        return linhas, total

    def resgates(self, key_id: int):
        return self.todos("SELECT * FROM redemptions WHERE key_id=? ORDER BY redeemed_at", key_id)

    def ja_resgatou(self, key_id: int, uid: int) -> bool:
        return self.um("SELECT 1 FROM redemptions WHERE key_id=? AND user_id=?", key_id, uid) is not None

    def reservar(self, key, uid: int, expira: int | None) -> int | None:
        """Consome um uso e cria o benefício. None se não há mais uso."""
        with self.con:
            cur = self.con.execute(
                "UPDATE keys SET uses_left=uses_left-1, "
                "status=CASE WHEN uses_left<=1 THEN 'esgotada' ELSE status END "
                "WHERE id=? AND uses_left>0 AND status='ativa'", (key["id"],))
            if cur.rowcount != 1:
                return None
            self.con.execute("INSERT INTO redemptions VALUES(?,?,?)", (key["id"], uid, agora()))
            cur = self.con.execute(
                "INSERT INTO benefits(guild_id,user_id,key_id,reward,role_id,expires_at) VALUES(?,?,?,?,?,?)",
                (key["guild_id"], uid, key["id"], key["reward"], key["role_id"], expira))
            return cur.lastrowid

    def desfazer(self, key_id: int, uid: int, beneficio_id: int) -> None:
        with self.con:
            self.con.execute(
                "UPDATE keys SET uses_left=uses_left+1, "
                "status=CASE WHEN status='esgotada' THEN 'ativa' ELSE status END WHERE id=?", (key_id,))
            self.con.execute("DELETE FROM redemptions WHERE key_id=? AND user_id=?", (key_id, uid))
            self.con.execute("DELETE FROM benefits WHERE id=?", (beneficio_id,))

    def revogar(self, key_id: int) -> None:
        self.rodar("UPDATE keys SET status='revogada' WHERE id=?", key_id)

    def deletar(self, key_id: int) -> None:
        with self.con:
            self.con.execute("DELETE FROM redemptions WHERE key_id=?", (key_id,))
            self.con.execute("DELETE FROM keys WHERE id=?", (key_id,))

    def expirar_keys(self):
        momento = agora()
        with self.con:
            linhas = self.con.execute(
                "SELECT * FROM keys WHERE status='ativa' AND expires_at<=?", (momento,)).fetchall()
            self.con.execute(
                "UPDATE keys SET status='expirada' WHERE status='ativa' AND expires_at<=?", (momento,))
        return linhas

    # ---------- benefícios ----------
    def beneficio(self, bid: int):
        return self.um("SELECT * FROM benefits WHERE id=?", bid)

    def beneficios_ativos(self, gid: int, uid: int):
        return self.todos("SELECT * FROM benefits WHERE active=1 AND guild_id=? AND user_id=?", gid, uid)

    def beneficio_por_canal(self, canal_id: int):
        return self.um("SELECT * FROM benefits WHERE active=1 AND (voice_id=? OR text_id=?)",
                       canal_id, canal_id)

    def vencidos(self):
        return self.todos("SELECT * FROM benefits WHERE active=1 AND expires_at<=?", agora())

    def ativar(self, bid: int, ativo: bool) -> None:
        self.rodar("UPDATE benefits SET active=? WHERE id=?", int(ativo), bid)
