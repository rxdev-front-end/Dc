# Seja VIP

Bot de keys VIP para Discord. Requer Python 3.10 ou mais novo.

## Instalação

1. Em https://discord.com/developers/applications crie um app.
2. Na aba **Bot**, gere o token. Nenhum intent privilegiado é necessário.
3. Extraia o zip e, dentro da pasta `seja_vip`, rode:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

4. Cole o token no `.env`.
5. Rode `python bot.py`. O console mostra o **link de convite** com as permissões certas.
6. Convide o bot. Em *Configurações do servidor > Cargos*, arraste o cargo do bot **acima** dos cargos VIP.

## Primeira configuração

1. `/config cargo_admin` (opcional)
2. `/config logs` com um canal só para a equipe
3. `/config categoria` para as calls
4. `/config duracao_calls 30d`
5. `/config embed`, `/config botao`, `/config mensagens`
6. No canal de resgate, `/config painel`
7. `/key criar`

Deixe sua DM aberta: os códigos completos só chegam por lá.

## Comandos

| Comando | Função |
|---|---|
| `/key criar` | cria uma ou várias keys |
| `/key listar` | lista paginada (opção `todas`) |
| `/key detalhes` | key completa na DM |
| `/key revogar` | desativa sem apagar |
| `/key deletar` | apaga a key |
| `/key resgatar` | resgata em nome de um membro |
| `/key exportar` | .txt das keys ativas na DM |
| `/config ...` | painel, embed, botao, mensagens, renovacao, cargo_admin, logs, categoria, duracao_calls, ver |
| `/painel` | painel do VIP (admin pode informar `usuario`) |

Nos campos de key, use o ID (`12` ou `#12`) ou o código.

## Durações

`12h`, `7d`, `2sem`, `1d 3h`, `permanente`, `nunca`. Para testes, `2min` (ou `2m`). Aqui `s` significa **semanas**.

## Variáveis das mensagens

`{usuario}` `{mencao}` `{recompensa}` `{duracao}` `{expira}` `{canal}` `{cargo}` `{servidor}`

## Regras de funcionamento

- A call nasce trancada: só o dono, os admins e quem ele liberar.
- **Destrancar** abre a voz para todos. O texto continua privado.
- **Remover** um membro bloqueia a entrada dele, mesmo destrancada.
- Um membro tem no máximo um benefício VIP ativo.
- Revogar ou deletar uma key não tira benefícios já entregues.
- Se o cargo VIP for removido na mão, o benefício é encerrado no próximo resgate.
- Anti-spam: 5 tentativas de resgate a cada 5 minutos.
- O Discord permite renomear um canal só 2 vezes a cada 10 minutos.

## Rodar 24/7 (Linux com systemd)

Crie `/etc/systemd/system/sejavip.service`, ajustando usuário e caminhos:

```ini
[Unit]
Description=Seja VIP
After=network-online.target
Wants=network-online.target

[Service]
User=SEU_USUARIO
WorkingDirectory=/home/SEU_USUARIO/seja_vip
ExecStart=/home/SEU_USUARIO/seja_vip/.venv/bin/python bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Depois: `sudo systemctl enable --now sejavip`

Em hospedagem de bots, envie os arquivos, defina `DISCORD_TOKEN` e use `python bot.py`. O disco precisa ser persistente.

## Render

- Comando de build: `pip install -r requirements.txt`. Comando de início: `python bot.py`.
- Variáveis: `DISCORD_TOKEN` e `GUILD_ID` (ID do servidor).
- Sem disco persistente, o banco é apagado a cada deploy ou reinício. Em plano pago, adicione um disco em `/var/data` e defina `DB_PATH=/var/data/sejavip.db`.
- Web Service gratuito dorme sem tráfego, e o bot fica offline.

## Arquivos gerados

- `sejavip.db`: banco de dados. Faça backup. Ele contém as keys completas.
- `sejavip.log`: erros e eventos.

Nunca compartilhe o `.env` nem o banco.
