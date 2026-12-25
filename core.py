"""Regras de negócio: permissões, logs, resgate, entrega e expiração."""
from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass

import discord

from util import (AZUL, CINZA, COR, VERDE, VERMELHO, agora, embed, fmt_data, fmt_duracao,
                  mascarar, nome_canal, nome_canal_texto, normalizar_codigo, preencher)

log = logging.getLogger("sejavip")

TIPOS = {"cargo": "Cargo VIP", "call": "Call privada"}


class ErroEntrega(Exception):
    pass


@dataclass
class Resultado:
    ok: bool
    embed: discord.Embed
    beneficio_id: int | None = None


# ---------- respostas e permissões ----------
async def avisar(interaction: discord.Interaction, texto: str, cor: int = COR, **kw) -> None:
    """Resposta efêmera padronizada."""
    e = embed(None, texto, cor)
    with contextlib.suppress(discord.HTTPException):
        if interaction.response.is_done():
            await interaction.followup.send(embed=e, ephemeral=True, **kw)
        else:
            await interaction.response.send_message(embed=e, ephemeral=True, **kw)


async def erro_interacao(interaction: discord.Interaction, erro: Exception) -> None:
    log.error("Erro em interação", exc_info=erro)
    if isinstance(erro, discord.Forbidden):
        texto = "❌ Falta permissão ao bot. Avise um administrador."
    else:
        texto = "❌ Algo deu errado. O erro foi registrado."
    await avisar(interaction, texto, VERMELHO)


def eh_admin(bot, membro) -> bool:
    if not isinstance(membro, discord.Member):
        return False
    if membro.guild_permissions.administrator:
        return True
    cargo = bot.db.cfg_id(membro.guild.id, "cargo_admin")
    return bool(cargo and membro.get_role(cargo))


async def exigir_admin(interaction: discord.Interaction) -> bool:
    if interaction.guild and eh_admin(interaction.client, interaction.user):
        return True
    await avisar(interaction, "🔒 Apenas administradores podem usar este comando.", VERMELHO)
    return False


# ---------- logs e DM ----------
async def registrar(bot, guild: discord.Guild, titulo: str, cor: int = AZUL,
                    campos: dict | None = None, descricao: str | None = None) -> None:
    campos = campos or {}
    log.info("[guild %s] %s | %s", guild.id, titulo, campos)
    canal_id = bot.db.cfg_id(guild.id, "canal_logs")
    canal = guild.get_channel(canal_id) if canal_id else None
    if canal is None:
        return
    e = embed(titulo, descricao, cor)
    for nome, valor in campos.items():
        e.add_field(name=nome, value=str(valor)[:1024] or "—", inline=True)
    e.add_field(name="Data e hora", value=fmt_data(agora()), inline=False)
    try:
        await canal.send(embed=e)
    except discord.HTTPException:
        log.exception("Falha ao enviar log para o canal %s", canal_id)


async def enviar_dm(bot, uid: int, **kw) -> bool:
    try:
        usuario = bot.get_user(uid) or await bot.fetch_user(uid)
        await usuario.send(**kw)
        return True
    except discord.HTTPException:
        return False


def recompensa_de(linha) -> str:
    """Descrição para key ou benefício."""
    return f"Cargo <@&{linha['role_id']}>" if linha["reward"] == "cargo" else "Call privada"


# ---------- call privada ----------
def perm_dono() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, connect=True, speak=True,
                                       send_messages=True, read_message_history=True)


def sobrescritas(bot, guild: discord.Guild, dono: discord.Member) -> dict:
    regras = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, connect=True, send_messages=True, embed_links=True,
            read_message_history=True, manage_channels=True, move_members=True),
        dono: perm_dono(),
    }
    cargo_id = bot.db.cfg_id(guild.id, "cargo_admin")
    cargo = guild.get_role(cargo_id) if cargo_id else None
    if cargo:
        regras[cargo] = perm_dono()
    return regras


async def criar_call(bot, membro: discord.Member, key):
    guild = membro.guild
    cat_id = key["category_id"] or bot.db.cfg_id(guild.id, "categoria")
    categoria = guild.get_channel(cat_id) if cat_id else None
    if not isinstance(categoria, discord.CategoryChannel):
        raise ErroEntrega("a categoria das calls não está configurada ou foi apagada")
    nome = nome_canal(membro.display_name)
    regras = sobrescritas(bot, guild, membro)
    motivo = f"Call VIP de {membro}"
    voz = await guild.create_voice_channel(f"⭐ {nome}", category=categoria,
                                           overwrites=regras, reason=motivo)
    try:
        texto = await guild.create_text_channel(nome_canal_texto(nome), category=categoria,
                                                overwrites=regras, reason=motivo)
    except discord.HTTPException:
        with contextlib.suppress(discord.HTTPException):
            await voz.delete(reason="Falha ao criar o canal de texto")
        raise
    return voz, texto


# ---------- resgate ----------
def mensagem(bot, membro: discord.Member, chave: str, cor: int, **extra) -> discord.Embed:
    variaveis = dict(usuario=discord.utils.escape_markdown(membro.display_name),
                     mencao=membro.mention, servidor=membro.guild.name,
                     recompensa="—", duracao="—", expira="—", canal="", cargo="")
    variaveis.update(extra)
    return embed(None, preencher(bot.db.cfg(membro.guild.id, chave) or "—", **variaveis), cor)


async def resgatar(bot, membro: discord.Member, digitado: str,
                   admin: discord.abc.User | None = None) -> Resultado:
    guild = membro.guild
    async with bot.trava(guild.id):
        await limpar_orfaos(bot, membro)
        key = bot.db.key_por_codigo(guild.id, normalizar_codigo(digitado))

        def falha(chave: str, **extra) -> Resultado:
            return Resultado(False, mensagem(bot, membro, chave, VERMELHO, **extra))

        if key is None or key["status"] == "revogada":
            return falha("msg_invalida")
        dados = {"recompensa": TIPOS[key["reward"]], "duracao": fmt_duracao(key["duration"])}
        vencida = key["expires_at"] is not None and key["expires_at"] <= agora()
        if key["status"] == "expirada" or vencida:
            return falha("msg_expirada", expira=fmt_data(key["expires_at"]), **dados)
        if bot.db.ja_resgatou(key["id"], membro.id):
            return falha("msg_ja_resgatada", **dados)
        if key["uses_left"] <= 0 or key["status"] != "ativa":
            return falha("msg_invalida")

        ativos = bot.db.beneficios_ativos(guild.id, membro.id)
        if ativos:
            b = ativos[0]
            return falha(
                "msg_ja_vip", recompensa=TIPOS[b["reward"]], expira=fmt_data(b["expires_at"]),
                cargo=f"<@&{b['role_id']}>" if b["reward"] == "cargo" else "",
                canal=f"<#{b['voice_id']}>" if b["voice_id"] else "")
        if key["reward"] == "cargo" and membro.get_role(key["role_id"]):
            return falha("msg_ja_vip", recompensa=TIPOS["cargo"], cargo=f"<@&{key['role_id']}>")

        expira = None if key["duration"] is None else agora() + key["duration"]
        bid = bot.db.reservar(key, membro.id, expira)
        if bid is None:
            return falha("msg_invalida")

        cargo_txt, canal_txt, voz, texto = "", "", None, None
        try:
            if key["reward"] == "cargo":
                cargo = guild.get_role(key["role_id"])
                if cargo is None:
                    raise ErroEntrega("o cargo desta key não existe mais")
                await membro.add_roles(cargo, reason="Key VIP resgatada")
                cargo_txt = cargo.mention
            else:
                voz, texto = await criar_call(bot, membro, key)
                bot.db.rodar("UPDATE benefits SET voice_id=?, text_id=? WHERE id=?",
                             voz.id, texto.id, bid)
                canal_txt = f"{voz.mention} {texto.mention}"
        except Exception as exc:  # qualquer falha devolve o uso da key
            bot.db.desfazer(key["id"], membro.id, bid)
            log.exception("Falha ao entregar a key %s", key["id"])
            await registrar(bot, guild, "⚠️ Falha na entrega", VERMELHO, {
                "Usuário": membro.mention, "Key": f"#{key['id']} {mascarar(key['code'])}",
                "Motivo": str(exc)[:500]})
            return Resultado(False, embed(
                None, "❌ Não consegui entregar seu benefício. Sua key **não** foi consumida. "
                      "Avise um administrador.", VERMELHO))

    if texto is not None:
        from views import publicar_painel  # importado aqui para evitar ciclo
        await publicar_painel(bot, texto, bot.db.beneficio(bid))
        await registrar(bot, guild, "📞 Call criada", AZUL, {
            "Dono": membro.mention, "Voz": voz.mention, "Texto": texto.mention})

    campos = {
        "Usuário": f"{membro.mention} (`{membro.id}`)",
        "Key": f"#{key['id']} `{mascarar(key['code'])}`",
        "Recompensa": recompensa_de(key),
        "Duração": fmt_duracao(key["duration"]),
        "Expira": fmt_data(expira),
    }
    if admin:
        campos["Resgate manual por"] = admin.mention
    await registrar(bot, guild, "🎁 Key resgatada", VERDE, campos)

    return Resultado(True, mensagem(
        bot, membro, "msg_sucesso", VERDE, recompensa=TIPOS[key["reward"]],
        duracao=fmt_duracao(key["duration"]), expira=fmt_data(expira),
        cargo=cargo_txt, canal=canal_txt), bid)


# ---------- encerramento e expiração ----------
async def encerrar(bot, b, motivo: str) -> bool:
    """Remove o cargo ou apaga a call. False = falhou e continua ativo."""
    guild = bot.get_guild(b["guild_id"])
    if guild is None or guild.unavailable:
        return False
    # inativa antes para o evento de canal apagado não processar de novo
    bot.db.ativar(b["id"], False)
    try:
        if b["reward"] == "cargo":
            cargo = guild.get_role(b["role_id"])
            if cargo:
                try:
                    membro = guild.get_member(b["user_id"]) or await guild.fetch_member(b["user_id"])
                    await membro.remove_roles(cargo, reason=motivo)
                except discord.NotFound:
                    pass  # saiu do servidor
        else:
            for canal_id in (b["voice_id"], b["text_id"]):
                canal = guild.get_channel(canal_id) if canal_id else None
                if canal:
                    with contextlib.suppress(discord.NotFound):
                        await canal.delete(reason=motivo)
    except discord.HTTPException:
        log.exception("Falha ao encerrar o benefício %s", b["id"])
        bot.db.ativar(b["id"], True)
        return False
    return True


async def expirar(bot, b) -> bool:
    """Chamar com a trava do servidor já adquirida."""
    guild = bot.get_guild(b["guild_id"])
    if guild is None or guild.unavailable:
        return False
    if not await encerrar(bot, b, "Benefício VIP expirado"):
        if b["id"] not in bot.falhas:
            bot.falhas.add(b["id"])
            await registrar(bot, guild, "⚠️ Falha ao expirar benefício", VERMELHO, {
                "Usuário": f"<@{b['user_id']}>", "Recompensa": recompensa_de(b),
                "O que fazer": "Confira permissões e a posição do cargo do bot. Tento de novo a cada minuto."})
        return False
    bot.falhas.discard(b["id"])
    nome = TIPOS[b["reward"]]
    dm = await enviar_dm(bot, b["user_id"], embed=embed(
        "⌛ Seu VIP expirou", f"Seu benefício (**{nome}**) em **{guild.name}** chegou ao fim.", CINZA))
    await registrar(bot, guild, "⌛ Benefício expirado", CINZA, {
        "Usuário": f"<@{b['user_id']}> (`{b['user_id']}`)",
        "Recompensa": recompensa_de(b),
        "Ação": "Cargo removido" if b["reward"] == "cargo" else "Call deletada",
        "Aviso por DM": "enviado" if dm else "DM fechada: aviso registrado aqui"})
    return True


async def limpar_orfaos(bot, membro: discord.Member) -> None:
    """Encerra benefícios vencidos ou que um admin removeu na mão."""
    for b in bot.db.beneficios_ativos(membro.guild.id, membro.id):
        if b["expires_at"] is not None and b["expires_at"] <= agora():
            await expirar(bot, b)
        elif b["reward"] == "cargo" and membro.get_role(b["role_id"]) is None:
            bot.db.ativar(b["id"], False)
            await registrar(bot, membro.guild, "🧹 Benefício encerrado", CINZA, {
                "Usuário": membro.mention, "Motivo": "o cargo foi removido manualmente"})
        elif b["reward"] == "call" and not (b["voice_id"] and membro.guild.get_channel(b["voice_id"])):
            if await encerrar(bot, b, "Call inexistente"):
                await registrar(bot, membro.guild, "🧹 Benefício encerrado", CINZA, {
                    "Usuário": membro.mention, "Motivo": "a call não existe mais"})


async def verificar_expiracoes(bot) -> None:
    por_guild: dict[int, list] = {}
    for key in bot.db.expirar_keys():
        por_guild.setdefault(key["guild_id"], []).append(key)
    for gid, keys in por_guild.items():
        guild = bot.get_guild(gid)
        if guild:
            lista = "\n".join(f"#{k['id']} `{mascarar(k['code'])}`" for k in keys[:30])
            if len(keys) > 30:
                lista += f"\n... e mais {len(keys) - 30}"
            await registrar(bot, guild, "⌛ Keys expiradas", CINZA, {"Total": len(keys)}, lista)

    for antigo in bot.db.vencidos():
        try:
            async with bot.trava(antigo["guild_id"]):
                b = bot.db.beneficio(antigo["id"])
                if b and b["active"]:
                    await expirar(bot, b)
        except Exception:
            log.exception("Erro ao expirar o benefício %s", antigo["id"])
