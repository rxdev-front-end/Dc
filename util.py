"""Utilitários: tempo, texto, embeds e limite de tentativas."""
from __future__ import annotations

import os
import re
import secrets
import time
import unicodedata
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

import discord

FUSO = ZoneInfo(os.getenv("BOT_TIMEZONE", "America/Sao_Paulo"))

COR = 0xF5B301
VERDE = 0x2ECC71
VERMELHO = 0xE74C3C
AZUL = 0x3498DB
CINZA = 0x95A5A6

# sem 0/O e 1/I para não confundir quem digita
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

_UNIDADES = {
    "m": 60, "min": 60, "minuto": 60, "minutos": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hora": 3600, "horas": 3600,
    "d": 86400, "dia": 86400, "dias": 86400,
    "s": 604800, "sem": 604800, "semana": 604800, "semanas": 604800,
}
_SEM_PRAZO = {"permanente", "perm", "nunca", "nunca expira"}
_MAXIMO = 3650 * 86400


def agora() -> int:
    return int(time.time())


def gerar_codigo() -> str:
    blocos = ("".join(secrets.choice(ALFABETO) for _ in range(4)) for _ in range(3))
    return "VIP-" + "-".join(blocos)


def mascarar(codigo: str) -> str:
    return f"VIP-****-****-{codigo[-4:]}"


def normalizar_codigo(texto: str) -> str:
    return re.sub(r"\s+", "", texto).upper()


def ler_duracao(texto: str) -> int | None:
    """'1d 3h' -> segundos. 'permanente'/'nunca' -> None."""
    t = texto.strip().lower()
    if t in _SEM_PRAZO:
        return None
    partes = re.findall(r"(\d+)\s*([a-z]+)", t)
    sobra = re.sub(r"\be\b|[\s,+]", "", re.sub(r"\d+\s*[a-z]+", " ", t))
    if not partes or sobra or any(u not in _UNIDADES for _, u in partes):
        raise ValueError("Duração inválida. Exemplos: `12h`, `7d`, `2sem`, `1d 3h`, `permanente`.")
    total = sum(int(n) * _UNIDADES[u] for n, u in partes)
    if not 0 < total <= _MAXIMO:
        raise ValueError("A duração deve ser maior que zero e de no máximo 10 anos.")
    return total


def fmt_duracao(segundos: int | None) -> str:
    if segundos is None:
        return "permanente"
    if segundos < 60:
        return "menos de 1 minuto"
    if segundos % 604800 == 0:
        n = segundos // 604800
        return f"{n} semana{'s' if n > 1 else ''}"
    partes = []
    for tamanho, nome in ((86400, "dia"), (3600, "hora"), (60, "minuto")):
        n, segundos = divmod(segundos, tamanho)
        if n:
            partes.append(f"{n} {nome}{'s' if n > 1 else ''}")
    if len(partes) == 1:
        return partes[0]
    return ", ".join(partes[:-1]) + " e " + partes[-1]


def fmt_data(ts: int | None) -> str:
    if ts is None:
        return "nunca"
    return datetime.fromtimestamp(ts, FUSO).strftime("%d/%m/%Y às %H:%M")


def nome_canal(texto: str, padrao: str = "membro", limite: int = 80) -> str:
    t = unicodedata.normalize("NFKC", texto)
    t = "".join(c for c in t if c.isalnum() or c in " -_")
    t = re.sub(r"\s+", " ", t).strip(" -_")
    return t[:limite].strip(" -_") or padrao


def nome_canal_texto(nome: str) -> str:
    return "vip-" + re.sub(r"[ _-]+", "-", nome.lower())


def ler_cor(texto: str) -> int:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", texto.strip())
    if not m:
        raise ValueError("Cor inválida. Use o formato `#F5B301`.")
    return int(m[1], 16)


def preencher(modelo: str, **variaveis: object) -> str:
    """Troca {variavel} em uma única passada. Desconhecidas ficam como estão."""
    return re.sub(r"\{(\w+)\}", lambda m: str(variaveis.get(m[1], m[0])), modelo)


def embed(titulo: str | None, descricao: str | None = None, cor: int = COR) -> discord.Embed:
    e = discord.Embed(
        title=titulo[:256] if titulo else None,
        description=descricao[:4096] if descricao else None,
        color=cor,
        timestamp=discord.utils.utcnow(),
    )
    e.set_footer(text="Seja VIP")
    return e


class Limite:
    """Janela deslizante: no máximo `maximo` usos a cada `janela` segundos."""

    def __init__(self, maximo: int, janela: float):
        self.maximo = maximo
        self.janela = janela
        self._usos: dict[object, deque[float]] = {}

    def tentar(self, chave: object) -> int:
        """0 se liberado, senão quantos segundos esperar."""
        momento = time.monotonic()
        fila = self._usos.setdefault(chave, deque())
        while fila and momento - fila[0] >= self.janela:
            fila.popleft()
        if len(fila) >= self.maximo:
            return int(self.janela - (momento - fila[0])) + 1
        fila.append(momento)
        return 0
