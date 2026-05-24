"""
Telegram Bot dịch Việt ↔ Hàn — Phiên bản tối giản
• Nhắn tiếng Việt → dịch sang tiếng Hàn
• Nhắn tiếng Hàn  → dịch sang tiếng Việt
• Nút [🔄 Dịch lại] nếu bản dịch chưa ưng
• Xoay vòng 3 API key khi bị rate limit
• Fix: lưu text vào bộ nhớ, tránh lỗi callback_data > 64 bytes
"""

import re
import logging
import google.generativeai as genai
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder, CommandHandler,
    MessageHandler, CallbackQueryHandler,
    ContextTypes, filters,
)


import os

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEYS = [
    os.environ["GEMINI_API_KEY_1"],
    os.environ["GEMINI_API_KEY_2"],
    os.environ["GEMINI_API_KEY_3"],
]


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_key_index = 0

def get_model():
    genai.configure(api_key=GEMINI_API_KEYS[_key_index])
    return genai.GenerativeModel("models/gemini-2.5-flash")

def rotate_key() -> bool:
    global _key_index
    if _key_index < len(GEMINI_API_KEYS) - 1:
        _key_index += 1
        logger.warning(f"Chuyển sang API key #{_key_index + 1}")
        return True
    return False


# ─── NHẬN DIỆN NGÔN NGỮ ─────────────────────────────

def detect_language(text: str) -> str:
    return "ko" if re.search(r"[\uAC00-\uD7A3\u1100-\u11FF\u3130-\u318F]", text) else "vi"


# ─── DỊCH VỚI GEMINI ────────────────────────────────

def translate(text: str, direction: str, alternate: bool = False) -> str:
    alt_note = (
        " Hãy dùng cách diễn đạt KHÁC, từ ngữ KHÁC so với cách dịch thông thường."
        if alternate else ""
    )
    if direction == "vi→ko":
        prompt = (
            f"Dịch câu tiếng Việt sau sang tiếng Hàn tự nhiên, thân mật.{alt_note}\n"
            f"Chỉ trả lời đúng 1 câu tiếng Hàn, không giải thích thêm.\n\n"
            f"Câu: {text}"
        )
    else:
        prompt = (
            f"Dịch câu tiếng Hàn sau sang tiếng Việt tự nhiên, thân mật.{alt_note}\n"
            f"Chỉ trả lời đúng 1 câu tiếng Việt, không giải thích thêm.\n\n"
            f"Câu: {text}"
        )

    for _ in range(len(GEMINI_API_KEYS)):
        try:
            model = get_model()
            return model.generate_content(prompt).text.strip()
        except Exception as e:
            err = str(e)
            if "429" in err or "quota" in err.lower() or "rate" in err.lower():
                logger.warning(f"Key #{_key_index + 1} bị rate limit!")
                if not rotate_key():
                    raise Exception("tất cả key đều bị rate limit")
            else:
                raise

    raise Exception("tất cả key đều bị rate limit")


# ─── HANDLERS ───────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Xin chào!\n\n"
        "🇻🇳 Nhắn tiếng Việt → tôi dịch sang tiếng Hàn\n"
        "🇰🇷 Nhắn tiếng Hàn  → tôi dịch sang tiếng Việt\n\n"
        "Nhắn tin ngay đi! 😊"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if not text:
        return

    lang      = detect_language(text)
    direction = "vi→ko" if lang == "vi" else "ko→vi"
    flag      = "🇰🇷" if direction == "vi→ko" else "🇻🇳"

    thinking = await update.message.reply_text("⏳")

    try:
        result = translate(text, direction)

        # Gửi tin nhắn tạm để lấy message_id làm key lưu bộ nhớ
        # → tránh lỗi callback_data vượt giới hạn 64 bytes của Telegram
        sent = await update.message.reply_text("...")
        msg_id = str(sent.message_id)

        if "pending" not in context.bot_data:
            context.bot_data["pending"] = {}
        context.bot_data["pending"][msg_id] = {
            "text": text,
            "direction": direction,
        }

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔄 Dịch lại", callback_data=f"retry|{msg_id}")
        ]])

        await thinking.delete()
        await sent.edit_text(f"{flag} {result}", reply_markup=keyboard)

    except Exception as e:
        logger.error(e)
        err_msg = str(e)
        if "tất cả" in err_msg:
            await thinking.edit_text("⏳ Tất cả key đang bận, thử lại sau 1 phút!")
        else:
            await thinking.edit_text("❌ Lỗi, thử lại nhé!")


async def handle_retry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("⏳ Đang dịch lại...")

    msg_id = query.data.split("|", 1)[1]
    pending = context.bot_data.get("pending", {})
    stored  = pending.get(msg_id)

    if not stored:
        await query.answer("⚠️ Không tìm thấy câu gốc, hãy nhắn lại!", show_alert=True)
        return

    text      = stored["text"]
    direction = stored["direction"]
    flag      = "🇰🇷" if direction == "vi→ko" else "🇻🇳"

    try:
        result   = translate(text, direction, alternate=True)
        new_text = f"{flag} {result}"

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔄 Dịch lại", callback_data=f"retry|{msg_id}")
        ]])

        try:
            await query.edit_message_text(new_text, reply_markup=keyboard)
        except Exception as edit_err:
            if "Message is not modified" in str(edit_err):
                await query.answer("⚠️ Bản dịch không thay đổi, thử lại lần nữa nhé!", show_alert=True)
            else:
                raise edit_err

    except Exception as e:
        logger.error(e)
        await query.answer("❌ Lỗi, thử lại nhé!", show_alert=True)


# ─── MAIN ───────────────────────────────────────────

def main():
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(handle_retry, pattern=r"^retry\|"))

    print("🤖 Bot đang chạy... Ctrl+C để dừng.")
    app.run_polling()


if __name__ == "__main__":
    main()