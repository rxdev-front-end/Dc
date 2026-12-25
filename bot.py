"""Seja VIP: ponto de entrada. Rode com `python bot.py`."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import traceback
from collections import defaultdict
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv

PASTA = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(PASTA, ".env"))  # antes dos módulos que leem variáveis

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands, tasks

from core import avisar, encerrar, erro_interacao, registrar, verificar_expiracoes
from db import Banco
from util import CINZA, VERMELHO, Limite

VERSAO = "2-sync-guild"
EXTENSOES = ("cog_keys", "cog_config", "cog_painel")

log = logging.getLogger("sejavip")


def configurar_logs() -> None:
    formato = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%d/%m/%Y %H:%M:%S")
    arquivo = RotatingFileHandler(os.path.join(PASTA, "sejavip.log"), maxBytes=2_000_000,
                                  backupCount=5, encoding="utf-8")
    console = logging.StreamHandler(sys.stdout)
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    for destino in (arquivo, console):
        destino.setFormatter(formato)
        raiz.addHandler(destino)


def ler_guild_id() -> int | None:
    bruto = os.getenv("GUILD_ID", "").strip().strip("\"'").strip()
    if not bruto:
        log.warning("GUILD_ID não definido: os comandos serão globais.")
        return None
    if not bruto.isdigit():
        log.error("GUILD_ID inválido (%r). Use só os números do ID do servidor.", bruto)
        return None
    return int(bruto)


def nomes(lista) -> str:
    partes = []
    for c in lista:
        if isinstance(c, app_commands.Group):
            partes.append(f"/{c.name} [{', '.join(s.name for s in c.commands)}]")
        else:
            partes.append(f"/{c.name}")
    return ", ".join(partes) or "nenhum"


class SejaVIP(commands.Bot):
    def __init__(self, caminho_db: str):
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),  # nenhum intent privilegiado
            help_command=None,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
        )
        self.db = Banco(caminho_db)
        self.guild_id = ler_guild_id()
        self.falhas: set[int] = set()
        self._travas: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.limite_resgate = Limite(5, 300)    # 5 tentativas a cada 5 min
        self.limite_painel = Limite(1, 3)       # 1 ação igual a cada 3 s
        self.limite_renomear = Limite(2, 600)   # limite do próprio Discord
        self._pronto = False
        self._web: web.AppRunner | None = None

    def trava(self, guild_id: int) -> asyncio.Lock:
        return self._travas[guild_id]

    # ---------- inicialização ----------
    async def setup_hook(self) -> None:
        await self.abrir_porta()
        await self.carregar_extensoes()  # sempre antes do sync
        await self.sincronizar_comandos()
        self.expiracao.start()

    async def carregar_extensoes(self) -> None:
        for nome in EXTENSOES:
            try:
                await self.load_extension(nome)
            except Exception:
                log.critical("FALHA ao carregar a extensão %s", nome)
                traceback.print_exc()
                raise  # bot pela metade é pior que deploy com erro
            log.info("Extensão carregada: %s", nome)
        self.tree.on_error = self.erro_comando
        log.info("Cogs ativos: %s", ", ".join(self.cogs))
        comandos = self.tree.get_commands()
        log.info("Comandos no bot.tree: %d -> %s", len(comandos), nomes(comandos))

    async def _sync(self, guild: discord.Object | None) -> bool:
        destino = f"na guild {guild.id}" if guild else "global"
        try:
            registrados = await self.tree.sync(guild=guild)
        except discord.Forbidden:
            log.error("Sync %s FALHOU (sem acesso). Confira: GUILD_ID é o ID do SERVIDOR, o bot "
                      "está nele e foi convidado com applications.commands.", destino)
            traceback.print_exc()
            return False
        except Exception:
            log.error("Sync %s FALHOU", destino)
            traceback.print_exc()
            return False
        log.info("Sync %s OK: o Discord registrou %d comando(s): %s", destino, len(registrados),
                 ", ".join(f"/{c.name}" for c in registrados) or "nenhum")
        return True

    async def sincronizar_comandos(self) -> None:
        log.info("ID da aplicação deste token: %s", self.application_id)
        if self.guild_id is None:
            await self._sync(None)
            return
        guild = discord.Object(id=self.guild_id)
        self.tree.clear_commands(guild=guild)
        self.tree.copy_global_to(guild=guild)
        locais = self.tree.get_commands(guild=guild)
        log.info("bot.tree.get_commands(guild): %d -> %s", len(locais), nomes(locais))
        if await self._sync(guild):
            # apaga do Discord os globais de deploys anteriores, para não duplicar
            self.tree.clear_commands(guild=None)
            log.info("Removendo comandos globais antigos (registrar 0 é o esperado).")
            await self._sync(None)
        else:
            log.warning("Tentando sync global como plano B.")
            await self._sync(None)

    async def abrir_porta(self) -> None:
        """Web Service do Render falha o deploy se nenhuma porta for aberta."""
        porta = os.getenv("PORT") or ("10000" if os.getenv("RENDER_SERVICE_TYPE") == "web" else None)
        if not porta:
            return

        async def ok(_):
            return web.Response(text="Seja VIP online")

        app = web.Application()
        app.router.add_get("/", ok)
        try:
            self._web = web.AppRunner(app, access_log=None)
            await self._web.setup()
            await web.TCPSite(self._web, "0.0.0.0", int(porta)).start()
        except Exception:
            log.error("Não consegui abrir a porta %s", porta)
            traceback.print_exc()
            return
        log.info("Porta %s aberta.", porta)

    async def close(self) -> None:
        if self._web:
            await self._web.cleanup()
        await super().close()

    # ---------- erros e tarefas ----------
    async def erro_comando(self, interaction: discord.Interaction, erro: app_commands.AppCommandError):
        if isinstance(erro, app_commands.CommandOnCooldown):
            return await avisar(interaction, f"⏳ Aguarde {erro.retry_after:.0f}s.", VERMELHO)
        if isinstance(erro, app_commands.CheckFailure):
            if not interaction.response.is_done():
                await avisar(interaction, "🔒 Você não pode usar este comando aqui.", VERMELHO)
            return
        await erro_interacao(interaction, getattr(erro, "original", erro))

    @tasks.loop(minutes=1)
    async def expiracao(self) -> None:
        try:
            await verificar_expiracoes(self)
        except Exception:  # o loop nunca pode morrer
            log.exception("Erro na verificação de expiração")

    @expiracao.before_loop
    async def antes_expiracao(self) -> None:
        await self.wait_until_ready()

    # ---------- eventos ----------
    async def on_ready(self) -> None:
        if self._pronto:  # on_ready repete a cada reconexão
            return
        self._pronto = True
        log.info("Online como %s em %d servidor(es).", self.user, len(self.guilds))
        for g in self.guilds:
            log.info("Servidor: %s (ID %s)", g.name, g.id)
        if self.guild_id:
            if self.get_guild(self.guild_id):
                log.info("GUILD_ID confere.")
            else:
                log.error("GUILD_ID %s NÃO é nenhum dos servidores acima. Corrija no Render.",
                          self.guild_id)
        perms = discord.Permissions(
            view_channel=True, send_messages=True, embed_links=True, attach_files=True,
            read_message_history=True, manage_channels=True, manage_roles=True,
            manage_messages=True, connect=True, speak=True, move_members=True)
        if hasattr(perms, "pin_messages"):
            perms.pin_messages = True
        log.info("Convite: %s", discord.utils.oauth_url(
            self.application_id, permissions=perms, scopes=("bot", "applications.commands")))

    async def on_message(self, message: discord.Message) -> None:
        return  # só comandos de barra

    async def on_guild_channel_delete(self, canal) -> None:
        b = self.db.beneficio_por_canal(canal.id)
        if not b:
            return
        if canal.id == b["text_id"]:
            self.db.rodar("UPDATE benefits SET text_id=NULL WHERE id=?", b["id"])
        elif await encerrar(self, b, "Call apagada manualmente"):
            await registrar(self, canal.guild, "🗑️ Call deletada", CINZA, {
                "Dono": f"<@{b['user_id']}>", "Motivo": "canal apagado manualmente"})

    async def on_error(self, evento: str, *args, **kwargs) -> None:
        log.exception("Erro no evento %s", evento)


def main() -> None:
    configurar_logs()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        sys.exit("Defina DISCORD_TOKEN nas variáveis de ambiente")
    caminho = os.getenv("DB_PATH") or os.path.join(PASTA, "sejavip.db")
    os.makedirs(os.path.dirname(os.path.abspath(caminho)), exist_ok=True)
    log.info("bot.py versão %s | Python %s | discord.py %s | banco: %s",
             VERSAO, sys.version.split()[0], discord.__version__, caminho)
    if os.getenv("RENDER") and not os.getenv("DB_PATH"):
        log.warning("BANCO EM DISCO TEMPORÁRIO: keys e VIPs somem no próximo deploy ou reinício.")
    SejaVIP(caminho).run(token, log_handler=None)


if __name__ == "__main__":
    main()
