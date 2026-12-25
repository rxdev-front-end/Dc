"""Comandos /config: embed, botão, mensagens, cargo, logs, categoria, duração."""
from __future__ import annotations

import contextlib

import discord
from discord import app_commands
from discord.ext import commands

from core import avisar, eh_admin, exigir_admin, registrar
from util import AZUL, VERDE, VERMELHO, embed, fmt_duracao, ler_cor, ler_duracao
from views import ModalSeguro, ResgateView

CAMPOS_EMBED = {"embed_titulo": "Título", "embed_descricao": "Descrição", "embed_cor": "Cor",
                "embed_imagem": "Imagem", "embed_thumbnail": "Thumbnail"}
CAMPOS_MSG = {"msg_sucesso": "Sucesso", "msg_invalida": "Key inválida",
              "msg_expirada": "Key expirada", "msg_ja_resgatada": "Key já resgatada",
              "msg_ja_vip": "Usuário já VIP"}
VARIAVEIS = "`{usuario}` `{mencao}` `{recompensa}` `{duracao}` `{expira}` `{canal}` `{cargo}` `{servidor}`"


def montar_resgate(valor):
    """`valor(chave)` devolve a configuração."""
    e = embed(valor("embed_titulo") or None, valor("embed_descricao") or None,
              ler_cor(valor("embed_cor")))
    if valor("embed_imagem"):
        e.set_image(url=valor("embed_imagem"))
    if valor("embed_thumbnail"):
        e.set_thumbnail(url=valor("embed_thumbnail"))
    return e, ResgateView(valor("botao_texto"), valor("botao_emoji"))


async def atualizar_painel(bot, guild: discord.Guild) -> bool:
    canal_id = bot.db.cfg_id(guild.id, "painel_canal")
    msg_id = bot.db.cfg_id(guild.id, "painel_mensagem")
    canal = guild.get_channel_or_thread(canal_id) if canal_id else None
    if canal is None or msg_id is None:
        return False
    e, view = montar_resgate(lambda c: bot.db.cfg(guild.id, c))
    try:
        await canal.get_partial_message(msg_id).edit(embed=e, view=view)
    except discord.HTTPException:
        return False
    return True


async def log_config(interaction: discord.Interaction, item: str, valor: str):
    await registrar(interaction.client, interaction.guild, "⚙️ Configuração alterada", AZUL,
                    {"Por": interaction.user.mention, "Item": item, "Novo valor": valor[:900] or "(vazio)"})


class ModalVisual(ModalSeguro):
    """Salva a embed/botão só depois que o Discord aceitar a pré-visualização."""

    async def salvar_com_previa(self, interaction: discord.Interaction, novos: dict[str, str]):
        bot, gid = interaction.client, interaction.guild_id
        if not eh_admin(bot, interaction.user):
            return await avisar(interaction, "🔒 Sem permissão.", VERMELHO)

        def valor(chave):
            return novos[chave] if chave in novos else bot.db.cfg(gid, chave)

        try:
            e, view = montar_resgate(valor)
        except ValueError as exc:
            return await avisar(interaction, f"❌ {exc}", VERMELHO)
        for item in view.children:
            item.disabled = True
        view.stop()
        try:
            await interaction.response.send_message(
                content="👀 Pré-visualização:", embed=e, view=view, ephemeral=True)
        except discord.HTTPException:
            return await avisar(interaction, "❌ O Discord recusou. Confira o emoji e os links.", VERMELHO)
        for chave, v in novos.items():
            bot.db.set_cfg(gid, chave, v)
        atualizado = await atualizar_painel(bot, interaction.guild)
        await avisar(interaction, "✅ Salvo." + (" Painel atualizado." if atualizado else
                     " Use `/config painel` para publicar."), VERDE)
        await log_config(interaction, ", ".join(novos), "\n".join(novos.values()))


class ModalEmbed(ModalVisual, title="Embed de resgate"):
    def __init__(self, bot, gid: int):
        super().__init__()
        self.entradas: dict[str, discord.ui.TextInput] = {}
        rotulos = {"embed_titulo": ("Título", 256), "embed_descricao": ("Descrição", 4000),
                   "embed_cor": ("Cor (hex, ex: #F5B301)", 7),
                   "embed_imagem": ("URL da imagem/banner", 500),
                   "embed_thumbnail": ("URL da thumbnail", 500)}
        for chave, (rotulo, maximo) in rotulos.items():
            campo = discord.ui.TextInput(
                default=bot.db.cfg(gid, chave)[:maximo], max_length=maximo, required=chave == "embed_cor",
                style=discord.TextStyle.paragraph if chave == "embed_descricao"
                else discord.TextStyle.short)
            self.entradas[chave] = campo
            self.add_item(discord.ui.Label(text=rotulo, component=campo))

    async def on_submit(self, interaction):
        novos = {c: campo.value.strip() for c, campo in self.entradas.items()}
        if not (novos["embed_titulo"] or novos["embed_descricao"]):
            return await avisar(interaction, "❌ Preencha título ou descrição.", VERMELHO)
        for chave in ("embed_imagem", "embed_thumbnail"):
            if novos[chave] and not novos[chave].startswith(("https://", "http://")):
                return await avisar(interaction, "❌ Links precisam começar com http(s)://", VERMELHO)
        await self.salvar_com_previa(interaction, novos)


class ModalBotao(ModalVisual, title="Botão de resgate"):
    def __init__(self, bot, gid: int):
        super().__init__()
        self.texto = discord.ui.TextInput(default=bot.db.cfg(gid, "botao_texto"), max_length=80)
        self.emoji = discord.ui.TextInput(default=bot.db.cfg(gid, "botao_emoji"),
                                          max_length=80, required=False)
        self.add_item(discord.ui.Label(text="Texto do botão", component=self.texto))
        self.add_item(discord.ui.Label(text="Emoji (🎁 ou <:nome:id>)", component=self.emoji))

    async def on_submit(self, interaction):
        await self.salvar_com_previa(interaction, {
            "botao_texto": self.texto.value.strip(), "botao_emoji": self.emoji.value.strip()})


class ModalMensagens(ModalSeguro, title="Mensagens automáticas"):
    def __init__(self, bot, gid: int):
        super().__init__()
        self.entradas: dict[str, discord.ui.TextInput] = {}
        for chave, rotulo in CAMPOS_MSG.items():
            campo = discord.ui.TextInput(default=bot.db.cfg(gid, chave)[:1500], max_length=1500,
                                         style=discord.TextStyle.paragraph)
            self.entradas[chave] = campo
            self.add_item(discord.ui.Label(text=rotulo, component=campo))

    async def on_submit(self, interaction):
        bot, gid = interaction.client, interaction.guild_id
        if not eh_admin(bot, interaction.user):
            return await avisar(interaction, "🔒 Sem permissão.", VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        mudou = []
        for chave, campo in self.entradas.items():
            if campo.value != bot.db.cfg(gid, chave):
                bot.db.set_cfg(gid, chave, campo.value)
                mudou.append(CAMPOS_MSG[chave])
        await avisar(interaction, f"✅ Mensagens salvas.\nVariáveis: {VARIAVEIS}", VERDE)
        if mudou:
            await log_config(interaction, "Mensagens", ", ".join(mudou))


@app_commands.guild_only()
class Config(commands.GroupCog, group_name="config", group_description="Configurar o Seja VIP"):
    def __init__(self, bot):
        self.bot = bot

    async def interaction_check(self, interaction):
        return await exigir_admin(interaction)

    async def _salvar(self, interaction, chave: str, valor: object, item: str, mostrar: str):
        self.bot.db.set_cfg(interaction.guild_id, chave, valor)
        await avisar(interaction, f"✅ {item}: {mostrar}", VERDE)
        await log_config(interaction, item, mostrar)

    @app_commands.command(name="painel", description="Cria ou recria a embed de resgate neste canal")
    @app_commands.checks.cooldown(1, 10)
    async def painel(self, interaction: discord.Interaction):
        bot, guild, canal = self.bot, interaction.guild, interaction.channel
        await interaction.response.defer(ephemeral=True, thinking=True)
        antigo_canal = bot.db.cfg_id(guild.id, "painel_canal")
        antigo_msg = bot.db.cfg_id(guild.id, "painel_mensagem")
        e, view = montar_resgate(lambda c: bot.db.cfg(guild.id, c))
        try:
            msg = await canal.send(embed=e, view=view)
        except discord.HTTPException:
            return await avisar(interaction, "❌ Não consegui enviar aqui. Confira permissões, "
                                             "emoji e links.", VERMELHO)
        anterior = guild.get_channel_or_thread(antigo_canal) if antigo_canal else None
        if anterior and antigo_msg:
            with contextlib.suppress(discord.HTTPException):
                await anterior.get_partial_message(antigo_msg).delete()
        bot.db.set_cfg(guild.id, "painel_canal", canal.id)
        bot.db.set_cfg(guild.id, "painel_mensagem", msg.id)
        await avisar(interaction, "✅ Painel de resgate publicado.", VERDE)
        await log_config(interaction, "Painel de resgate", canal.mention)

    @app_commands.command(name="embed", description="Edita título, descrição, cor, imagem e thumbnail")
    async def editar_embed(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ModalEmbed(self.bot, interaction.guild_id))

    @app_commands.command(name="botao", description="Edita o texto e o emoji do botão")
    async def botao(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ModalBotao(self.bot, interaction.guild_id))

    @app_commands.command(name="mensagens", description="Edita as mensagens do resgate")
    async def mensagens(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ModalMensagens(self.bot, interaction.guild_id))

    @app_commands.command(name="renovacao", description="Edita o aviso de renovação do painel VIP")
    async def renovacao(self, interaction: discord.Interaction,
                        texto: app_commands.Range[str, 1, 1000]):
        await self._salvar(interaction, "msg_renovacao", texto, "Aviso de renovação", texto)

    @app_commands.command(name="cargo_admin", description="Define o cargo que administra o bot")
    @app_commands.describe(cargo="Deixe vazio para remover")
    async def cargo_admin(self, interaction: discord.Interaction, cargo: discord.Role | None = None):
        if not interaction.user.guild_permissions.administrator:
            return await avisar(interaction, "🔒 Só administradores do servidor.", VERMELHO)
        if cargo and cargo.is_default():
            return await avisar(interaction, "❌ Não use @everyone.", VERMELHO)
        await self._salvar(interaction, "cargo_admin", cargo.id if cargo else "",
                           "Cargo de admin", cargo.mention if cargo else "removido")

    @app_commands.command(name="logs", description="Define o canal de logs")
    async def logs(self, interaction: discord.Interaction, canal: discord.TextChannel):
        p = canal.permissions_for(interaction.guild.me)
        if not (p.view_channel and p.send_messages and p.embed_links):
            return await avisar(interaction, "❌ Preciso ver, enviar e inserir links nesse canal.",
                                VERMELHO)
        await self._salvar(interaction, "canal_logs", canal.id, "Canal de logs", canal.mention)

    @app_commands.command(name="categoria", description="Categoria padrão das calls privadas")
    async def categoria(self, interaction: discord.Interaction, categoria: discord.CategoryChannel):
        await self._salvar(interaction, "categoria", categoria.id, "Categoria das calls", categoria.name)

    @app_commands.command(name="duracao_calls", description="Duração padrão das calls")
    @app_commands.describe(duracao="Ex: 12h, 30d, 2sem, permanente")
    async def duracao_calls(self, interaction: discord.Interaction, duracao: str):
        try:
            segundos = ler_duracao(duracao)
        except ValueError as exc:
            return await avisar(interaction, f"❌ {exc}", VERMELHO)
        await self._salvar(interaction, "duracao_call", "perm" if segundos is None else segundos,
                           "Duração padrão das calls", fmt_duracao(segundos))

    @app_commands.command(name="ver", description="Mostra todas as configurações atuais")
    async def ver(self, interaction: discord.Interaction):
        db, gid = self.bot.db, interaction.guild_id

        def cfg(chave):
            return db.cfg(gid, chave)

        def ref(chave, formato):
            return formato.format(cfg(chave)) if cfg(chave) else "não definido"

        duracao = cfg("duracao_call")
        e = embed("⚙️ Configurações do Seja VIP")
        e.add_field(name="Cargo admin", value=ref("cargo_admin", "<@&{}>"))
        e.add_field(name="Canal de logs", value=ref("canal_logs", "<#{}>"))
        e.add_field(name="Categoria", value=ref("categoria", "<#{}>"))
        e.add_field(name="Duração das calls",
                    value=fmt_duracao(None if duracao == "perm" else int(duracao)))
        link = "não publicado"
        if cfg("painel_mensagem"):
            link = (f"[abrir](https://discord.com/channels/{gid}/{cfg('painel_canal')}/"
                    f"{cfg('painel_mensagem')})")
        e.add_field(name="Painel de resgate", value=link)
        e.add_field(name="Botão", value=f"{cfg('botao_emoji')} {cfg('botao_texto')}".strip() or "—")
        visual = "\n".join(f"**{rot}:** {cfg(c)[:150] or '—'}" for c, rot in CAMPOS_EMBED.items())
        e.add_field(name="Embed", value=visual[:1024], inline=False)
        for chave, rotulo in CAMPOS_MSG.items():
            e.add_field(name=f"Msg: {rotulo}", value=cfg(chave)[:400] or "—", inline=False)
        e.add_field(name="Aviso de renovação", value=cfg("msg_renovacao")[:400] or "—", inline=False)
        e.add_field(name="Variáveis", value=VARIAVEIS, inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Config(bot))
