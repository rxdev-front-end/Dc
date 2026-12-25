"""Interface: botão de resgate, modais, painel do VIP, confirmação e paginação."""
from __future__ import annotations

import contextlib
import logging

import discord
from discord import app_commands

from core import (avisar, eh_admin, encerrar, enviar_dm, erro_interacao, limpar_orfaos,
                  perm_dono, registrar, resgatar)
from util import (AZUL, CINZA, VERDE, VERMELHO, agora, embed, fmt_data, fmt_duracao,
                  nome_canal, nome_canal_texto)

log = logging.getLogger("sejavip")
Estilo = discord.ButtonStyle


class ViewSegura(discord.ui.View):
    async def on_error(self, interaction, error, item):
        await erro_interacao(interaction, error)


class ModalSeguro(discord.ui.Modal):
    async def on_error(self, interaction, error):
        await erro_interacao(interaction, error)


# ================= confirmação e paginação =================
class Confirmar(ViewSegura):
    """`acao(interaction)` devolve o texto final. Texto iniciado em ❌ fica vermelho."""

    def __init__(self, autor_id: int, acao):
        super().__init__(timeout=60)
        self.autor_id = autor_id
        self.acao = acao

    async def interaction_check(self, interaction):
        return interaction.user.id == self.autor_id

    @discord.ui.button(label="Confirmar", style=Estilo.danger)
    async def sim(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(embed=embed(None, "⏳ Processando...", CINZA), view=None)
        texto = await self.acao(interaction)
        cor = VERMELHO if texto.startswith("❌") else VERDE
        with contextlib.suppress(discord.HTTPException):
            await interaction.edit_original_response(embed=embed(None, texto, cor))

    @discord.ui.button(label="Cancelar", style=Estilo.secondary)
    async def nao(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(embed=embed(None, "Ação cancelada.", CINZA), view=None)


async def pedir_confirmacao(interaction: discord.Interaction, pergunta: str, acao) -> None:
    await interaction.response.send_message(
        embed=embed("⚠️ Confirmação", pergunta, VERMELHO),
        view=Confirmar(interaction.user.id, acao), ephemeral=True)


class Paginador(ViewSegura):
    """`render(pagina)` devolve (embed, total_de_paginas)."""

    def __init__(self, autor_id: int, render):
        super().__init__(timeout=300)
        self.autor_id = autor_id
        self.render = render
        self.pagina = 0

    def primeira(self) -> discord.Embed:
        e, total = self.render(0)
        self._botoes(total)
        return e

    def _botoes(self, total: int):
        self.anterior.disabled = self.pagina <= 0
        self.proxima.disabled = self.pagina >= total - 1

    async def interaction_check(self, interaction):
        return interaction.user.id == self.autor_id and eh_admin(interaction.client, interaction.user)

    async def _ir(self, interaction, passo: int):
        self.pagina = max(self.pagina + passo, 0)
        e, total = self.render(self.pagina)
        self.pagina = min(self.pagina, total - 1)
        self._botoes(total)
        await interaction.response.edit_message(embed=e, view=self)

    @discord.ui.button(label="◀ Anterior", style=Estilo.secondary)
    async def anterior(self, interaction, _):
        await self._ir(interaction, -1)

    @discord.ui.button(label="Próxima ▶", style=Estilo.secondary)
    async def proxima(self, interaction, _):
        await self._ir(interaction, 1)


# ================= resgate =================
class ModalResgate(ModalSeguro, title="Resgatar Key"):
    codigo = discord.ui.Label(
        text="Digite sua key",
        component=discord.ui.TextInput(placeholder="VIP-XXXX-XXXX-XXXX", min_length=4, max_length=30))

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        espera = bot.limite_resgate.tentar((interaction.guild_id, interaction.user.id))
        if espera:
            return await avisar(interaction, f"🐢 Muitas tentativas. Aguarde {espera}s.", VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        r = await resgatar(bot, interaction.user, self.codigo.component.value)
        extra = {}
        if r.ok:
            view = discord.ui.View(timeout=None)
            view.add_item(BotaoPainel("abrir", r.beneficio_id))
            extra["view"] = view
        await interaction.followup.send(embed=r.embed, ephemeral=True, **extra)


class ResgateView(ViewSegura):
    def __init__(self, texto: str = "Resgatar Key", emoji: str = "🎁"):
        super().__init__(timeout=None)
        botao = discord.ui.Button(label=texto or None, emoji=emoji or None,
                                  style=Estilo.success, custom_id="sejavip:resgatar")
        botao.callback = self.abrir
        self.add_item(botao)

    async def abrir(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await avisar(interaction, "Use este botão dentro do servidor.", VERMELHO)
        await interaction.response.send_modal(ModalResgate())


# ================= painel do VIP =================
ACOES = {
    "abrir": ("Abrir meu painel", "🎛️", Estilo.primary, 0),
    "trancar": ("Trancar", "🔒", Estilo.secondary, 0),
    "destrancar": ("Destrancar", "🔓", Estilo.secondary, 0),
    "membros": ("Membros", "👥", Estilo.secondary, 0),
    "renomear": ("Renomear", "✏️", Estilo.secondary, 0),
    "ajustes": ("Limite e bitrate", "⚙️", Estilo.secondary, 1),
    "tempo": ("Tempo restante", "⏳", Estilo.secondary, 1),
    "transferir": ("Transferir", "🔁", Estilo.primary, 1),
    "deletar": ("Deletar call", "🗑️", Estilo.danger, 1),
}


class BotaoPainel(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"sejavip:p:(?P<acao>[a-z]+):(?P<bid>[0-9]+)"):
    """O ID do benefício vai no custom_id, então o botão sobrevive a reinícios."""

    def __init__(self, acao: str, bid: int):
        rotulo, emoji, estilo, linha = ACOES[acao]
        super().__init__(discord.ui.Button(label=rotulo, emoji=emoji, style=estilo, row=linha,
                                           custom_id=f"sejavip:p:{acao}:{bid}"))
        self.acao = acao
        self.bid = bid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["acao"], int(match["bid"]))

    async def callback(self, interaction: discord.Interaction):
        try:
            await acao_painel(interaction, self.acao, self.bid)
        except Exception as exc:
            await erro_interacao(interaction, exc)


def checar(interaction: discord.Interaction, bid: int):
    """(benefício, None) se o usuário pode agir, senão (None, motivo)."""
    bot = interaction.client
    b = bot.db.beneficio(bid)
    if not b or not b["active"] or b["guild_id"] != interaction.guild_id:
        return None, "Esse benefício não está mais ativo."
    if interaction.user.id != b["user_id"] and not eh_admin(bot, interaction.user):
        return None, "🔒 Só o dono ou um administrador pode usar isso."
    if b["expires_at"] is not None and b["expires_at"] <= agora():
        return None, "Esse benefício já expirou."
    return b, None


def canais(guild: discord.Guild, b):
    return guild.get_channel(b["voice_id"] or 0), guild.get_channel(b["text_id"] or 0)


def restante(b) -> str:
    return "sem prazo" if b["expires_at"] is None else fmt_duracao(max(b["expires_at"] - agora(), 0))


def montar_painel(bot, b):
    if b["reward"] == "cargo":
        e = embed("🎛️ Seu painel VIP")
        e.add_field(name="Cargo", value=f"<@&{b['role_id']}>")
        e.add_field(name="Expira em", value=fmt_data(b["expires_at"]))
        e.add_field(name="Tempo restante", value=restante(b))
        e.add_field(name="ℹ️ Renovação",
                    value=bot.db.cfg(b["guild_id"], "msg_renovacao")[:1024] or "—", inline=False)
        return e, None
    e = embed("🎛️ Painel da call VIP", "Apenas o dono (ou um admin) pode usar os botões.")
    e.add_field(name="Dono", value=f"<@{b['user_id']}>")
    e.add_field(name="Call", value=f"<#{b['voice_id']}>" if b["voice_id"] else "—")
    e.add_field(name="Expira em", value=fmt_data(b["expires_at"]))
    e.add_field(name="Acesso", inline=False,
                value="🔒 Trancada: você, admins e quem você liberar.\n🔓 Destrancada: qualquer membro.")
    view = discord.ui.View(timeout=None)
    for acao in ACOES:
        if acao != "abrir":
            view.add_item(BotaoPainel(acao, b["id"]))
    return e, view


async def publicar_painel(bot, canal: discord.TextChannel, b) -> None:
    e, view = montar_painel(bot, b)
    try:
        msg = await canal.send(content=f"<@{b['user_id']}>", embed=e, view=view)
    except discord.HTTPException:
        log.exception("Não consegui publicar o painel do benefício %s", b["id"])
        return
    with contextlib.suppress(discord.HTTPException):
        await msg.pin()


async def abrir_painel(interaction: discord.Interaction, b) -> None:
    e, view = montar_painel(interaction.client, b)
    extra = {"view": view} if view else {}
    await interaction.response.send_message(embed=e, ephemeral=True, **extra)


async def acao_painel(interaction: discord.Interaction, acao: str, bid: int):
    bot = interaction.client
    b, motivo = checar(interaction, bid)
    if motivo:
        return await avisar(interaction, motivo, VERMELHO)
    if acao == "abrir":
        return await abrir_painel(interaction, b)

    guild = interaction.guild
    voz, _ = canais(guild, b)
    if b["reward"] != "call" or voz is None:
        return await avisar(interaction, "❌ A call não foi encontrada.", VERMELHO)
    if acao == "tempo":
        return await avisar(interaction, f"⏳ Tempo restante: **{restante(b)}**\n"
                                         f"📅 Expira: {fmt_data(b['expires_at'])}", AZUL)
    espera = bot.limite_painel.tentar((interaction.user.id, acao))
    if espera:
        return await avisar(interaction, f"⏳ Aguarde {espera}s.", VERMELHO)

    if acao in ("trancar", "destrancar"):
        trancar = acao == "trancar"
        await interaction.response.defer(ephemeral=True, thinking=True)
        regra = voz.overwrites_for(guild.default_role)
        regra.update(view_channel=not trancar, connect=not trancar)
        await voz.set_permissions(guild.default_role, overwrite=regra,
                                  reason=f"{acao} por {interaction.user}")
        await avisar(interaction, "🔒 Call trancada." if trancar else "🔓 Call destrancada.", VERDE)
    elif acao == "renomear":
        await interaction.response.send_modal(ModalRenomear(bid, voz.name))
    elif acao == "ajustes":
        await interaction.response.send_modal(ModalAjustes(bid, voz))
    elif acao == "membros":
        # alvos fora do cache chegam como Object; só cargos são descartados
        liberados = [f"<@{alvo.id}>" for alvo, regra in voz.overwrites.items()
                     if not isinstance(alvo, discord.Role)
                     and getattr(alvo, "type", None) is not discord.Role
                     and alvo.id not in (b["user_id"], guild.me.id) and regra.connect]
        await interaction.response.send_message(
            embed=embed("👥 Quem pode entrar", ", ".join(liberados)[:4000] or "Só você e os admins."),
            view=VistaMembros(bid), ephemeral=True)
    elif acao == "transferir":
        await interaction.response.send_message(
            embed=embed("🔁 Transferir posse", "Escolha o novo dono da call."),
            view=VistaTransferir(bid), ephemeral=True)
    elif acao == "deletar":
        await pedir_deletar(interaction, bid)


async def pedir_deletar(interaction: discord.Interaction, bid: int):
    bot = interaction.client

    async def executar(inter: discord.Interaction) -> str:
        async with bot.trava(inter.guild_id):
            b, motivo = checar(inter, bid)
            if motivo:
                return f"❌ {motivo}"
            ok = await encerrar(bot, b, f"Call deletada por {inter.user}")
        if not ok:
            return "❌ Não consegui deletar. Confira as permissões do bot."
        await registrar(bot, inter.guild, "🗑️ Call deletada", CINZA, {
            "Dono": f"<@{b['user_id']}>", "Por": inter.user.mention})
        return "✅ Call deletada."

    await pedir_confirmacao(
        interaction, "Deletar a call? Seu benefício **acaba agora** e não há como desfazer.", executar)


class ModalRenomear(ModalSeguro, title="Renomear call"):
    nome = discord.ui.Label(text="Novo nome", component=discord.ui.TextInput(max_length=80))

    def __init__(self, bid: int, atual: str):
        super().__init__()
        self.bid = bid
        self.nome.component.default = nome_canal(atual)

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        b, motivo = checar(interaction, self.bid)
        if motivo:
            return await avisar(interaction, motivo, VERMELHO)
        voz, texto = canais(interaction.guild, b)
        novo = nome_canal(self.nome.component.value, padrao="")
        if voz is None or not novo:
            return await avisar(interaction, "❌ Nome inválido ou call inexistente.", VERMELHO)
        # o Discord só aceita 2 renomeações por canal a cada 10 minutos
        espera = bot.limite_renomear.tentar(voz.id)
        if espera:
            return await avisar(interaction, f"⏳ Limite do Discord. Tente em {fmt_duracao(espera)}.",
                                VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await voz.edit(name=f"⭐ {novo}", reason=f"Renomeada por {interaction.user}")
        if texto:
            await texto.edit(name=nome_canal_texto(novo))
        await avisar(interaction, f"✏️ Call renomeada para **{novo}**.", VERDE)


class ModalAjustes(ModalSeguro, title="Limite e bitrate"):
    limite = discord.ui.Label(text="Limite de usuários (0 = sem limite)",
                              component=discord.ui.TextInput(max_length=2))
    bitrate = discord.ui.Label(text="Bitrate em kbps",
                               component=discord.ui.TextInput(max_length=3))

    def __init__(self, bid: int, voz: discord.VoiceChannel):
        super().__init__()
        self.bid = bid
        self.limite.component.default = str(voz.user_limit)
        self.bitrate.component.default = str(voz.bitrate // 1000)

    async def on_submit(self, interaction: discord.Interaction):
        b, motivo = checar(interaction, self.bid)
        if motivo:
            return await avisar(interaction, motivo, VERMELHO)
        voz, _ = canais(interaction.guild, b)
        maximo = int(interaction.guild.bitrate_limit // 1000)
        try:
            limite = int(self.limite.component.value)
            bitrate = int(self.bitrate.component.value)
            if not (0 <= limite <= 99 and 8 <= bitrate <= maximo):
                raise ValueError
        except ValueError:
            return await avisar(interaction, f"❌ Limite: 0 a 99. Bitrate: 8 a {maximo} kbps.", VERMELHO)
        if voz is None:
            return await avisar(interaction, "❌ A call não existe mais.", VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await voz.edit(user_limit=limite, bitrate=bitrate * 1000, reason=f"Ajuste por {interaction.user}")
        await avisar(interaction, f"⚙️ Limite: **{limite or 'sem limite'}** · Bitrate: **{bitrate} kbps**", VERDE)


class VistaMembros(ViewSegura):
    def __init__(self, bid: int):
        super().__init__(timeout=180)
        self.bid = bid

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="➕ Liberar membros", max_values=10)
    async def liberar(self, interaction, select):
        await self._aplicar(interaction, select.values, True)

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="➖ Remover e bloquear membros",
                       max_values=10)
    async def remover(self, interaction, select):
        await self._aplicar(interaction, select.values, False)

    async def _aplicar(self, interaction: discord.Interaction, escolhidos, permitir: bool):
        bot = interaction.client
        b, motivo = checar(interaction, self.bid)
        if motivo:
            return await avisar(interaction, motivo, VERMELHO)
        voz, texto = canais(interaction.guild, b)
        if voz is None:
            return await avisar(interaction, "❌ A call não existe mais.", VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        feitos, ignorados = [], 0
        for m in escolhidos:
            if (not isinstance(m, discord.Member) or m.bot or m.id == b["user_id"]
                    or eh_admin(bot, m)):
                ignorados += 1
                continue
            if permitir:
                await voz.set_permissions(m, overwrite=discord.PermissionOverwrite(
                    view_channel=True, connect=True, speak=True))
                if texto:
                    await texto.set_permissions(m, overwrite=discord.PermissionOverwrite(
                        view_channel=True, send_messages=True, read_message_history=True))
            else:
                await voz.set_permissions(m, overwrite=discord.PermissionOverwrite(connect=False))
                if texto:
                    await texto.set_permissions(m, overwrite=None)
                if m.voice and m.voice.channel and m.voice.channel.id == voz.id:
                    with contextlib.suppress(discord.HTTPException):
                        await m.move_to(None, reason="Removido pelo dono da call")
            feitos.append(m.mention)
        resumo = f"{'✅ Liberados' if permitir else '🚫 Removidos'}: {', '.join(feitos) or 'ninguém'}"
        if ignorados:
            resumo += f"\nIgnorados (bots, dono ou admins): {ignorados}"
        await avisar(interaction, resumo, VERDE)


class VistaTransferir(ViewSegura):
    def __init__(self, bid: int):
        super().__init__(timeout=120)
        self.bid = bid

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Novo dono")
    async def escolher(self, interaction: discord.Interaction, select):
        bot = interaction.client
        novo = select.values[0]
        b, motivo = checar(interaction, self.bid)
        if motivo:
            return await avisar(interaction, motivo, VERMELHO)
        if not isinstance(novo, discord.Member) or novo.bot or novo.id == b["user_id"]:
            return await avisar(interaction, "❌ Escolha outro membro.", VERMELHO)

        async def executar(inter: discord.Interaction) -> str:
            guild = inter.guild
            async with bot.trava(guild.id):
                b, motivo = checar(inter, self.bid)
                if motivo:
                    return f"❌ {motivo}"
                await limpar_orfaos(bot, novo)
                if bot.db.beneficios_ativos(guild.id, novo.id):
                    return "❌ Esse membro já é VIP."
                voz, texto = canais(guild, b)
                if voz is None:
                    return "❌ A call não existe mais."
                existentes = [c for c in (voz, texto) if c]
                for canal in existentes:
                    await canal.set_permissions(novo, overwrite=perm_dono())
                bot.db.rodar("UPDATE benefits SET user_id=? WHERE id=?", novo.id, b["id"])
                with contextlib.suppress(discord.NotFound):
                    antigo = await guild.fetch_member(b["user_id"])
                    for canal in existentes:
                        await canal.set_permissions(antigo, overwrite=None)
            await registrar(bot, guild, "🔁 Posse transferida", AZUL, {
                "De": f"<@{b['user_id']}>", "Para": novo.mention, "Por": inter.user.mention})
            await enviar_dm(bot, novo.id, embed=embed(
                "🎁 Você recebeu uma call VIP",
                f"Agora você é o dono de {voz.mention} em **{guild.name}**.\n"
                f"Expira: {fmt_data(b['expires_at'])}. Use `/painel`."))
            return f"✅ Posse transferida para {novo.mention}."

        await pedir_confirmacao(interaction, f"Transferir a call para {novo.mention}?", executar)


# ================= /painel =================
@app_commands.command(name="painel", description="Abre o painel do seu benefício VIP")
@app_commands.describe(usuario="(Admin) Ver o painel de outro membro")
@app_commands.guild_only()
@app_commands.checks.cooldown(3, 15)
async def comando_painel(interaction: discord.Interaction, usuario: discord.Member | None = None):
    bot = interaction.client
    if usuario and usuario.id != interaction.user.id and not eh_admin(bot, interaction.user):
        return await avisar(interaction, "🔒 Só admins podem ver o painel de outra pessoa.", VERMELHO)
    alvo = usuario or interaction.user
    ativos = bot.db.beneficios_ativos(interaction.guild_id, alvo.id)
    if not ativos or (ativos[0]["expires_at"] is not None and ativos[0]["expires_at"] <= agora()):
        return await avisar(interaction, "Nenhum benefício VIP ativo.", CINZA)
    await abrir_painel(interaction, ativos[0])
