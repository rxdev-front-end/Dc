"""Comandos /key: criar, listar, detalhes, revogar, deletar, resgatar, exportar."""
from __future__ import annotations

import io
import math

import discord
from discord import app_commands
from discord.ext import commands

from core import (TIPOS, avisar, eh_admin, enviar_dm, exigir_admin, recompensa_de,
                  registrar, resgatar)
from util import (AZUL, CINZA, VERDE, VERMELHO, agora, embed, fmt_data, fmt_duracao,
                  ler_duracao, mascarar)
from views import Paginador, pedir_confirmacao

STATUS = {"ativa": "🟢 ativa", "esgotada": "⚫ esgotada",
          "expirada": "⌛ expirada", "revogada": "⛔ revogada"}
POR_PAGINA = 5


def status_de(k) -> str:
    if k["status"] == "ativa" and k["expires_at"] is not None and k["expires_at"] <= agora():
        return STATUS["expirada"]
    return STATUS[k["status"]]


def ficha(bot, k, completa: bool = False, max_resgates: int = 5) -> str:
    resgates = bot.db.resgates(k["id"])
    quem = ", ".join(f"<@{r['user_id']}>" for r in resgates[:max_resgates]) or "ninguém"
    if len(resgates) > max_resgates:
        quem += f" (+{len(resgates) - max_resgates})"
    codigo = k["code"] if completa else mascarar(k["code"])
    linhas = [
        f"**#{k['id']}** `{codigo}` · {status_de(k)}",
        f"🎁 {recompensa_de(k)} · ⏳ {fmt_duracao(k['duration'])}",
        f"🔢 Usos restantes: {k['uses_left']}/{k['max_uses']}",
        f"📅 Resgatável até: {fmt_data(k['expires_at'])}",
        f"👤 Resgatada por: {quem}",
    ]
    if k["note"]:
        linhas.append(f"📝 {k['note']}")
    return "\n".join(linhas)


def arquivo_txt(linhas: list[str], nome: str) -> discord.File:
    return discord.File(io.BytesIO("\n".join(linhas).encode("utf-8")), filename=nome)


def cargo_proibido(bot, guild: discord.Guild, cargo: discord.Role) -> str | None:
    if cargo.is_default() or cargo.managed:
        return "Esse cargo não pode ser entregue."
    if cargo >= guild.me.top_role:
        return f"Coloque o cargo do bot **acima** de {cargo.mention} na lista de cargos."
    p = cargo.permissions
    if any((p.administrator, p.manage_guild, p.manage_roles, p.manage_channels, p.ban_members,
            p.kick_members, p.manage_webhooks, p.manage_messages, p.moderate_members,
            p.mention_everyone)):
        return "Cargos com permissões de moderação não podem ser entregues por key."
    if cargo.id == bot.db.cfg_id(guild.id, "cargo_admin"):
        return "O cargo de admin do bot não pode ser entregue por key."
    return None


async def sugerir_key(interaction: discord.Interaction, atual: str):
    bot = interaction.client
    if not eh_admin(bot, interaction.user):
        return []
    termo = atual.strip().lower().lstrip("#")
    linhas, _ = bot.db.listar_keys(interaction.guild_id, False, 0, 500)
    opcoes = []
    for k in linhas:
        rotulo = f"#{k['id']} · {mascarar(k['code'])} · {k['note'] or TIPOS[k['reward']]}"[:100]
        if termo in rotulo.lower():
            opcoes.append(app_commands.Choice(name=rotulo, value=str(k["id"])))
        if len(opcoes) == 25:
            break
    return opcoes


@app_commands.guild_only()
class Keys(commands.GroupCog, group_name="key", group_description="Gerenciar keys VIP"):
    def __init__(self, bot):
        self.bot = bot

    async def interaction_check(self, interaction):
        return await exigir_admin(interaction)

    async def _achar(self, interaction, ref: str):
        k = self.bot.db.buscar_key(interaction.guild_id, ref)
        if k is None:
            await avisar(interaction, "❌ Key não encontrada.", VERMELHO)
        return k

    @app_commands.command(name="criar", description="Cria uma ou várias keys VIP")
    @app_commands.describe(
        recompensa="O que o usuário ganha", duracao="Ex: 12h, 7d, 2sem, permanente",
        validade="Prazo para resgatar. Ex: 7d, nunca", usos="Quantas pessoas podem usar cada key",
        quantidade="Quantas keys gerar", cargo="Cargo entregue (keys de cargo)",
        categoria="Categoria da call (vazio = padrão)", observacao="Nota interna, só admins veem")
    @app_commands.choices(recompensa=[app_commands.Choice(name="Cargo VIP", value="cargo"),
                                      app_commands.Choice(name="Call privada", value="call")])
    @app_commands.checks.cooldown(2, 10)
    async def criar(self, interaction: discord.Interaction,
                    recompensa: app_commands.Choice[str],
                    duracao: str | None = None,
                    validade: str = "nunca",
                    usos: app_commands.Range[int, 1, 10000] = 1,
                    quantidade: app_commands.Range[int, 1, 100] = 1,
                    cargo: discord.Role | None = None,
                    categoria: discord.CategoryChannel | None = None,
                    observacao: app_commands.Range[str, 1, 200] | None = None):
        bot, guild, tipo = self.bot, interaction.guild, recompensa.value
        try:
            prazo = ler_duracao(validade)
            if duracao is not None:
                dur = ler_duracao(duracao)
            elif tipo == "call":
                padrao = bot.db.cfg(guild.id, "duracao_call")
                dur = None if padrao == "perm" else int(padrao)
            else:
                raise ValueError("Informe a `duracao` para keys de cargo (ex: `30d` ou `permanente`).")
        except ValueError as exc:
            return await avisar(interaction, f"❌ {exc}", VERMELHO)

        if tipo == "cargo":
            if cargo is None:
                return await avisar(interaction, "❌ Escolha o `cargo`.", VERMELHO)
            problema = cargo_proibido(bot, guild, cargo)
            # quem não é administrador do servidor não distribui cargo acima do seu
            if not problema and not interaction.user.guild_permissions.administrator \
                    and cargo >= interaction.user.top_role:
                problema = "Você não pode criar keys de um cargo igual ou acima do seu."
            if problema:
                return await avisar(interaction, f"❌ {problema}", VERMELHO)
            categoria = None
        else:
            cargo = None
            cat_id = categoria.id if categoria else bot.db.cfg_id(guild.id, "categoria")
            if not cat_id or not isinstance(guild.get_channel(cat_id), discord.CategoryChannel):
                return await avisar(interaction, "❌ Informe a `categoria` ou use `/config categoria`.",
                                    VERMELHO)

        await interaction.response.defer(ephemeral=True, thinking=True)
        expira = None if prazo is None else agora() + prazo
        codigos = bot.db.criar_keys(
            quantidade, guild_id=guild.id, reward=tipo, role_id=cargo.id if cargo else None,
            category_id=categoria.id if categoria else None, duration=dur, expires_at=expira,
            usos=usos, note=observacao, created_by=interaction.user.id)

        premio = f"Cargo {cargo.name}" if cargo else "Call privada"
        resumo = (f"**Recompensa:** {premio}\n**Duração:** {fmt_duracao(dur)}\n"
                  f"**Usos por key:** {usos}\n**Resgatável até:** {fmt_data(expira)}")
        conteudo = {}
        if len(codigos) <= 10:
            resumo += "\n```\n" + "\n".join(codigos) + "\n```"
        else:
            conteudo["file"] = arquivo_txt(codigos, "keys.txt")
        dm = await enviar_dm(bot, interaction.user.id,
                             embed=embed(f"🔑 {len(codigos)} key(s) criada(s)", resumo), **conteudo)

        mascaradas = "\n".join(f"`{mascarar(c)}`" for c in codigos[:10])
        if len(codigos) > 10:
            mascaradas += f"\n... e mais {len(codigos) - 10}"
        await registrar(bot, guild, "🔑 Keys criadas", AZUL, {
            "Por": interaction.user.mention, "Recompensa": cargo.mention if cargo else premio,
            "Duração": fmt_duracao(dur), "Quantidade": len(codigos), "Usos por key": usos,
            "Validade": fmt_data(expira)}, mascaradas)
        aviso = ("📬 Códigos completos enviados na sua DM." if dm else
                 "⚠️ Sua DM está fechada. Abra e use `/key exportar`.")
        await interaction.followup.send(
            embed=embed("✅ Keys criadas", f"{mascaradas}\n\n{aviso}", VERDE), ephemeral=True)

    @app_commands.command(name="listar", description="Lista as keys com paginação")
    @app_commands.describe(todas="Incluir esgotadas, expiradas e revogadas")
    async def listar(self, interaction: discord.Interaction, todas: bool = False):
        bot, gid = self.bot, interaction.guild_id

        def render(pagina: int):
            linhas, total = bot.db.listar_keys(gid, not todas, pagina, POR_PAGINA)
            paginas = max(math.ceil(total / POR_PAGINA), 1)
            if not linhas and total:
                pagina = paginas - 1
                linhas, _ = bot.db.listar_keys(gid, not todas, pagina, POR_PAGINA)
            texto = "\n\n".join(ficha(bot, k) for k in linhas) or "Nenhuma key."
            titulo = "🔑 Todas as keys" if todas else "🔑 Keys ativas"
            return embed(f"{titulo} · {total} · pág. {min(pagina, paginas - 1) + 1}/{paginas}",
                         texto), paginas

        vista = Paginador(interaction.user.id, render)
        await interaction.response.send_message(embed=vista.primeira(), view=vista, ephemeral=True)

    @app_commands.command(name="detalhes", description="Envia os detalhes completos de uma key na sua DM")
    @app_commands.describe(key="ID ou código da key")
    @app_commands.autocomplete(key=sugerir_key)
    async def detalhes(self, interaction: discord.Interaction, key: str):
        k = await self._achar(interaction, key)
        if k is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        texto = ficha(self.bot, k, completa=True, max_resgates=60)
        texto += f"\n🛠️ Criada por <@{k['created_by']}> em {fmt_data(k['created_at'])}"
        dm = await enviar_dm(self.bot, interaction.user.id,
                             embed=embed(f"🔑 Key #{k['id']} · {interaction.guild.name}", texto))
        await avisar(interaction, "📬 Detalhes enviados na sua DM." if dm else
                     "❌ Sua DM está fechada. Abra para receber a key completa.",
                     VERDE if dm else VERMELHO)

    @app_commands.command(name="revogar", description="Desativa uma key sem apagar")
    @app_commands.describe(key="ID ou código da key")
    @app_commands.autocomplete(key=sugerir_key)
    async def revogar(self, interaction: discord.Interaction, key: str):
        await self._destruir(interaction, key, apagar=False)

    @app_commands.command(name="deletar", description="Apaga uma key do sistema")
    @app_commands.describe(key="ID ou código da key")
    @app_commands.autocomplete(key=sugerir_key)
    async def deletar(self, interaction: discord.Interaction, key: str):
        await self._destruir(interaction, key, apagar=True)

    async def _destruir(self, interaction, ref: str, apagar: bool):
        k = await self._achar(interaction, ref)
        if k is None:
            return
        bot = self.bot
        verbo = "Deletar" if apagar else "Revogar"
        nome = f"#{k['id']} `{mascarar(k['code'])}`"

        async def executar(inter: discord.Interaction) -> str:
            if not eh_admin(bot, inter.user):
                return "❌ Sem permissão."
            async with bot.trava(inter.guild_id):
                (bot.db.deletar if apagar else bot.db.revogar)(k["id"])
            await registrar(bot, inter.guild, "🗑️ Key deletada" if apagar else "⛔ Key revogada",
                            CINZA, {"Key": nome, "Por": inter.user.mention})
            return f"✅ Key {nome} {'deletada' if apagar else 'revogada'}."

        await pedir_confirmacao(
            interaction, f"{verbo} a key {nome}?\nBenefícios já entregues continuam ativos.", executar)

    @app_commands.command(name="resgatar", description="Resgata uma key em nome de um membro")
    @app_commands.describe(usuario="Quem vai receber", key="ID ou código da key")
    @app_commands.autocomplete(key=sugerir_key)
    @app_commands.checks.cooldown(3, 15)
    async def resgatar_manual(self, interaction: discord.Interaction,
                              usuario: discord.Member, key: str):
        if usuario.bot:
            return await avisar(interaction, "❌ Bots não podem ser VIP.", VERMELHO)
        await interaction.response.defer(ephemeral=True, thinking=True)
        k = self.bot.db.buscar_key(interaction.guild_id, key)
        r = await resgatar(self.bot, usuario, k["code"] if k else key, admin=interaction.user)
        if r.ok:
            dm = await enviar_dm(self.bot, usuario.id, embed=r.embed)
            nota = f"✅ Entregue a {usuario.mention}." + ("" if dm else " (DM do membro fechada)")
        else:
            nota = f"❌ Não foi possível resgatar para {usuario.mention}. Resposta abaixo:"
        await interaction.followup.send(
            embeds=[embed(None, nota, VERDE if r.ok else VERMELHO), r.embed], ephemeral=True)

    @app_commands.command(name="exportar", description="Exporta as keys ativas em .txt (na sua DM)")
    @app_commands.checks.cooldown(1, 30)
    async def exportar(self, interaction: discord.Interaction):
        guild = interaction.guild
        keys, total = self.bot.db.listar_keys(guild.id, True, 0, -1)
        if not total:
            return await avisar(interaction, "Não há keys ativas.", CINZA)
        await interaction.response.defer(ephemeral=True, thinking=True)
        linhas = [f"SEJA VIP | keys ativas de {guild.name} | {fmt_data(agora())}", ""]
        for k in keys:
            if k["reward"] == "cargo":
                cargo = guild.get_role(k["role_id"])
                premio = f"Cargo {cargo.name if cargo else k['role_id']}"
            else:
                premio = "Call privada"
            linhas.append(
                f"{k['code']} | #{k['id']} | {premio} | duração: {fmt_duracao(k['duration'])} | "
                f"usos: {k['uses_left']}/{k['max_uses']} | validade: {fmt_data(k['expires_at'])} | "
                f"obs: {(k['note'] or '-').replace(chr(10), ' ')}")
        dm = await enviar_dm(self.bot, interaction.user.id,
                             embed=embed("📄 Exportação de keys", f"{total} key(s) ativa(s)."),
                             file=arquivo_txt(linhas, "keys_ativas.txt"))
        if dm:
            await registrar(self.bot, guild, "📄 Keys exportadas", AZUL,
                            {"Por": interaction.user.mention, "Total": total})
        await avisar(interaction, "📬 Arquivo enviado na sua DM." if dm else
                     "❌ Sua DM está fechada.", VERDE if dm else VERMELHO)


async def setup(bot):
    await bot.add_cog(Keys(bot))
