"""Offline Telegram UI shell. No HTTP, polling, token, or live HH transport."""
from collections import deque

from .reply_flow import BotReceipt, TelegramPreview


class SyntheticBot:
    """API-shaped synthetic receipts and method records, never network."""
    def __init__(self, bot, *, first_id=100):
        self.bot = bot
        self.next_id = first_id
        self.calls = []

    def edit_markup(self, receipt, markup):
        self.calls.append(("editMessageReplyMarkup", {
            "chat_id":receipt.chat,"message_id":receipt.message,"reply_markup":markup}))

    def send(self, packet):
        self.calls.append(("sendMessage", packet))
        self.next_id += 1
        return BotReceipt(packet["chat_id"],packet["message_thread_id"],
                          self.next_id,self.bot,True,packet["text"])

    def ack(self, packet):
        self.calls.append(("answerCallbackQuery", packet))


class OfflineReplyUI:
    """Exact Telegram contract and separate synthetic Pi worker."""
    def __init__(self, ctl, private_topic, bot):
        if type(bot) is not SyntheticBot or bot.bot != ctl.policy.bot:
            raise ValueError("live_bot_disabled")
        self.ctl=ctl
        self.private_topic=private_topic
        self.gateway=TelegramPreview(ctl,private_topic,defer=True)
        self.bot=bot
        self.seen=set()
        self.seen_order=deque()

    def register(self,receipt,order):
        if type(self.bot) is not SyntheticBot:
            raise ValueError("live_bot_disabled")
        if self.private_topic(receipt.chat,receipt.topic) is not True:
            raise ValueError("topic_not_private")
        markup=self.ctl.register(receipt,order)
        self.bot.edit_markup(receipt,markup)
        return markup

    def receive(self, update, *, authenticated=False):
        if type(self.bot) is not SyntheticBot:
            raise ValueError("live_bot_disabled")
        if authenticated is not True or type(update) is not dict:
            raise ValueError("invalid_update")
        uid=update.get("update_id")
        if type(uid) is not int or uid<0:
            raise ValueError("invalid_update")
        # No raw user text/updates retained in replay cache.
        if uid in self.seen:
            return {"kind":"duplicate"}
        self.seen.add(uid)
        self.seen_order.append(uid)
        if len(self.seen_order)>4096:
            self.seen.remove(self.seen_order.popleft())
        callback=update.get("callback_query")
        cb_id=callback.get("id") if type(callback) is dict else None
        try:
            result=self.gateway.update(update,authenticated=authenticated)
        except (ValueError,TypeError):
            if type(cb_id) is str and cb_id:
                self.bot.ack({"callback_query_id":cb_id,"text":"Действие недоступно","show_alert":True})
            return {"kind":"rejected"}
        if "answer_callback_query" in result:
            self.bot.ack(result["answer_callback_query"])
        if result["kind"] in ("prompt","preview"):
            receipt=self.bot.send(result["packet"])
            if result["kind"]=="prompt":
                self.ctl.bind_prompt(result["session"],receipt)
            else:
                self.ctl.bind_preview(result["session"],receipt)
            return {"kind":result["kind"],"receipt":receipt,
                    "packet":result["packet"]}
        return {"kind":result["kind"]}

    def process_next(self):
        return self.ctl.process_next(self.private_topic)
