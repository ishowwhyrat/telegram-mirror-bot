# Telegram Mirror Bot
Post in one source channel; the bot copies it (text, media, albums) to all connected channels (no forward label). Edits sync too.
Reply `/del` to a post in the source channel to delete it everywhere.

Secrets: BOT_TOKEN (from @BotFather), OWNER_ID (from @userinfobot).
Bot must be admin (Post + Delete messages) in the source and every destination channel.

Owner commands (private chat with bot): /setsource, /addchat, /removechat, /listchats
Always-on host: set RUN_FOREVER=1 and run `python bot.py`.
