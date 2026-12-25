"""Extensão do painel VIP: /painel e os botões que sobrevivem a reinícios."""
from views import BotaoPainel, ResgateView, comando_painel


async def setup(bot):
    bot.add_view(ResgateView())
    bot.add_dynamic_items(BotaoPainel)
    bot.tree.add_command(comando_painel)
