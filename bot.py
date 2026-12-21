"""Telegram mirror bot.
Post in your SOURCE channel -> bot copies it to every connected channel (no
"Forwarded from" label). Reply "/del" to a post in the source channel -> bot
deletes it from the source and from all connected channels. Edits and
multi-photo albums are synced too.
"""
import json, os, time
import requests

TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
FOREVER = os.environ.get("RUN_FOREVER") == "1"   # 1 = always-on host, else run once
API = f"https://api.telegram.org/bot{TOKEN}"
FILES = {"channels": "channels.json", "config": "config.json",
         "state": "state.json", "messages": "messages.json"}
MAX_MAP = 1000   # how many mirrored posts to remember (for deleting)


def load_db():
    db = {}
    for k, p in FILES.items():
        try:
            with open(p) as f:
                db[k] = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            db[k] = {}
    return db


def save_db(db):
    for k, p in FILES.items():
        with open(p, "w") as f:
            json.dump(db[k], f, indent=1)


def api(method, _timeout=20, **params):
    try:
        return requests.post(f"{API}/{method}", json=params, timeout=_timeout).json()
    except Exception as e:
        return {"ok": False, "description": str(e)}


def reply(chat_id, text):
    api("sendMessage", chat_id=chat_id, text=text)


def rights_error(chat_id, bot_id):
    m = api("getChatMember", chat_id=chat_id, user_id=bot_id).get("result", {})
    if m.get("status") == "creator":
        return None
    if m.get("status") != "administrator":
        return "Make the bot an admin of that channel first."
    if not m.get("can_post_messages") or not m.get("can_delete_messages"):
        return "Give the bot the 'Post messages' and 'Delete messages' permissions."
    return None


# ---------- owner commands (private chat with the bot) ----------
def handle_owner(m, db, bot_id):
    me = m["chat"]["id"]
    parts = m["text"].split()
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1] if len(parts) > 1 else None
    channels, cfg = db["channels"], db["config"]

    if cmd in ("/start", "/help"):
        reply(me, "/setsource @channel - the channel you post in\n"
                  "/addchat @channel - add a destination channel\n"
                  "/removechat @channel - remove a destination\n"
                  "/listchats - show source and destinations\n\n"
                  "To delete everywhere: reply /del to the post in the source channel.")
    elif cmd in ("/setsource", "/addchat"):
        if not arg:
            reply(me, f"Usage: {cmd} @channelusername (or numeric ID)")
            return
        chat = api("getChat", chat_id=arg)
        if not chat.get("ok"):
            reply(me, "Can't find that chat. Check the name.")
            return
        c = chat["result"]
        err = rights_error(c["id"], bot_id)
        if err:
            reply(me, err)
            return
        info = {"title": c.get("title", ""), "username": c.get("username", "")}
        if cmd == "/setsource":
            cfg["source"] = c["id"]
            cfg["source_info"] = info
            channels.pop(str(c["id"]), None)
            reply(me, f"Source set: {info['title']}")
        else:
            if c["id"] == cfg.get("source"):
                reply(me, "That's your source channel. Add a different one.")
                return
            channels[str(c["id"])] = info
            reply(me, f"Added: {info['title']}")
    elif cmd == "/removechat":
        key = next((k for k, v in channels.items()
                    if arg and (arg == k or arg.lstrip("@").lower() == v["username"].lower())), None)
        if key:
            reply(me, f"Removed: {channels.pop(key)['title']}")
        else:
            reply(me, "That chat isn't in the list.")
    elif cmd == "/listchats":
        src = cfg.get("source_info", {}).get("title", "not set")
        dests = "\n".join(f"- {v['title']}" for v in channels.values()) or "none yet"
        reply(me, f"Source: {src}\nDestinations:\n{dests}")


# ---------- source channel posts ----------
ALBUMS = {}   # media_group_id -> [source message ids] waiting to be copied together


def remember(db, mid, sent, group):
    db["messages"][str(mid)] = {"sent": sent, "group": group}
    while len(db["messages"]) > MAX_MAP:
        db["messages"].pop(next(iter(db["messages"])))


def sent_of(entry):
    return entry.get("sent", entry) if entry else {}


def mirror_single(post, db):
    src, mid = post["chat"]["id"], post["message_id"]
    sent = {}
    for ch in db["channels"]:
        r = api("copyMessage", chat_id=int(ch), from_chat_id=src, message_id=mid)
        if r.get("ok"):
            sent[ch] = r["result"]["message_id"]
        else:
            print("Copy failed:", ch, r.get("description"))
    remember(db, mid, sent, [mid])


def flush_albums(db):
    src = db["config"].get("source")
    for gid, ids in list(ALBUMS.items()):
        ids = sorted(ids)
        sent = {i: {} for i in ids}
        for ch in db["channels"]:
            r = api("copyMessages", chat_id=int(ch), from_chat_id=src, message_ids=ids)
            res = r.get("result", [])
            if r.get("ok") and len(res) == len(ids):
                for i, m in zip(ids, res):
                    sent[i][ch] = m["message_id"]
            else:
                print("Album copy failed:", ch, r.get("description"))
        for i in ids:
            remember(db, i, sent[i], ids)
    ALBUMS.clear()


def delete_everywhere(src, target_id, db):
    entry = db["messages"].get(str(target_id))
    group = entry.get("group", [target_id]) if entry else [target_id]
    per_channel = {}
    for gid in group:
        for ch, mid in sent_of(db["messages"].pop(str(gid), {})).items():
            per_channel.setdefault(ch, []).append(mid)
    for ch, mids in per_channel.items():
        api("deleteMessages", chat_id=int(ch), message_ids=mids)
    api("deleteMessages", chat_id=src, message_ids=group)


def handle_channel_post(post, db):
    src = db["config"].get("source")
    if src is None or post["chat"]["id"] != src:
        return
    text = (post.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    if cmd == "/del":
        flush_albums(db)
        target = post.get("reply_to_message")
        if target:
            delete_everywhere(src, target["message_id"], db)
        api("deleteMessage", chat_id=src, message_id=post["message_id"])
        return
    if post.get("media_group_id"):
        ALBUMS.setdefault(post["media_group_id"], []).append(post["message_id"])
        return
    flush_albums(db)   # keep the original order of posts
    mirror_single(post, db)


def handle_edit(post, db):
    if post["chat"]["id"] != db["config"].get("source"):
        return
    flush_albums(db)
    entry = db["messages"].get(str(post["message_id"]))
    if not entry:
        return
    for ch, mid in sent_of(entry).items():
        if post.get("text"):
            r = api("editMessageText", chat_id=int(ch), message_id=mid,
                    text=post["text"], entities=post.get("entities", []))
        else:   # media post: sync the caption (empty if it was removed)
            r = api("editMessageCaption", chat_id=int(ch), message_id=mid,
                    caption=post.get("caption", ""),
                    caption_entities=post.get("caption_entities", []))
        if not r.get("ok") and "not modified" not in str(r.get("description")):
            print("Edit failed:", ch, r.get("description"))


def process(u, db, bot_id):
    if "channel_post" in u:
        handle_channel_post(u["channel_post"], db)
    elif "edited_channel_post" in u:
        handle_edit(u["edited_channel_post"], db)
    elif "message" in u:
        m = u["message"]
        if m.get("text") and m["chat"]["type"] == "private" and m["from"]["id"] == OWNER_ID:
            handle_owner(m, db, bot_id)


def is_fresh_album_post(u):
    p = u.get("channel_post")
    return bool(p and p.get("media_group_id") and time.time() - p.get("date", 0) < 10)


def main():
    db = load_db()
    bot_id = api("getMe").get("result", {}).get("id")
    while True:
        wait = 2 if ALBUMS else (50 if FOREVER else 0)
        res = api("getUpdates", _timeout=65, offset=db["state"].get("offset", 0), limit=100,
                  timeout=wait,
                  allowed_updates=["message", "channel_post", "edited_channel_post"])
        updates = res.get("result", [])
        stop = False
        for u in updates:
            # run-once mode: leave a brand-new album for the next run so it isn't split
            if not FOREVER and is_fresh_album_post(u):
                stop = True
                break
            db["state"]["offset"] = u["update_id"] + 1
            try:
                process(u, db, bot_id)
            except Exception as e:
                print("Error handling update:", e)
        if not any("media_group_id" in (u.get("channel_post") or {}) for u in updates):
            flush_albums(db)   # no more album parts arriving: copy the album now
        if updates:
            save_db(db)
        if stop or (not updates and not FOREVER):
            break
        if not updates and not res.get("ok"):
            time.sleep(5)
    flush_albums(db)
    save_db(db)


if __name__ == "__main__":
    main()
