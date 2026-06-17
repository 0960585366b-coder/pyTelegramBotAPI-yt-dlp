import os
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import telebot
from telebot import types
import yt_dlp

# Load environment variables from .env if present
ENV_PATH = os.path.join(os.path.dirname(__file__), '.env')
if os.path.exists(ENV_PATH):
    with open(ENV_PATH, 'r') as f:
        for line in f:
            if not line.strip() or line.strip().startswith('#'):
                continue
            if '=' not in line:
                continue
            k, v = line.strip().split('=', 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k not in os.environ:
                os.environ[k] = v

TOKEN = os.getenv('BOT_TOKEN')
CHANNEL_USERNAME = os.getenv('CHANNEL_USERNAME', '@Zhgh78')
MAX_SEND_SIZE = int(os.getenv('MAX_SEND_SIZE', str(50 * 1024 * 1024)))  # 50 MB default

# Tunable: number of concurrent download/upload workers
MAX_WORKERS = int(os.getenv('MAX_WORKERS', '3'))

if not TOKEN:
    raise RuntimeError('BOT_TOKEN is not set. Please create a .env file or set the BOT_TOKEN environment variable.')

bot = telebot.TeleBot(TOKEN)

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)


def check_subscription(user_id):
    try:
        member = bot.get_chat_member(CHANNEL_USERNAME, user_id)
        return member.status in ['member', 'administrator', 'creator']
    except Exception as exc:
        logging.warning("check_subscription failed for %s: %s", user_id, exc)
        return False


def worker_process(user_id, url, status_message_id):
    """
    Runs in a worker thread: download with yt-dlp, check size, send appropriate media.
    Edits the status message as progress.
    """
    try:
        downloads_dir = 'downloads'
        os.makedirs(downloads_dir, exist_ok=True)
        # Use a safe outtmpl; yt-dlp will generate a filename from title
        ydl_opts = {
            'outtmpl': os.path.join(downloads_dir, f'{user_id}_%(title)s.%(ext)s'),
            'format': 'best[ext=mp4]/best',
            'noplaylist': True,
            'quiet': True,
            'no_warnings': True,
        }
        logging.info("Worker: starting download for user=%s url=%s", user_id, url)
        try:
            bot.edit_message_text("قيد التحميل ⏳ (سيصلك عند الانتهاء)", user_id, status_message_id)
        except Exception:
            pass

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

        if not os.path.exists(filename):
            raise RuntimeError("ملف التنزيل لم يُوجد بعد التحميل")

        size = os.path.getsize(filename)
        logging.info("Worker: downloaded file=%s size=%d", filename, size)
        if size > MAX_SEND_SIZE:
            try:
                bot.edit_message_text("فشل: الملف أكبر من 50MB، لا يمكن إرساله عبر التليجرام.", user_id, status_message_id)
            except Exception:
                pass
            os.remove(filename)
            return

        try:
            bot.edit_message_text("جاري الرفع ☁️", user_id, status_message_id)
        except Exception:
            pass

        # Show typing/upload action
        try:
            bot.send_chat_action(user_id, 'upload_video')
        except Exception:
            pass

        lower = filename.lower()
        try:
            if lower.endswith(('.mp4', '.mkv', '.webm', '.mov')):
                with open(filename, 'rb') as video:
                    bot.send_video(user_id, video, caption="تم التحميل ✅")
            elif lower.endswith(('.jpg', '.jpeg', '.png', '.webp')):
                with open(filename, 'rb') as photo:
                    bot.send_photo(user_id, photo, caption="تم التحميل ✅")
            else:
                with open(filename, 'rb') as doc:
                    bot.send_document(user_id, doc, caption="تم التحميل ✅")
            logging.info("Worker: sent file to user=%s filename=%s", user_id, filename)
        finally:
            try:
                os.remove(filename)
            except Exception:
                pass
        try:
            bot.delete_message(user_id, status_message_id)
        except Exception:
            pass
    except Exception as e:
        logging.error("Worker failure for user=%s url=%s: %s\n%s", user_id, url, e, traceback.format_exc())
        try:
            bot.edit_message_text("فشل التحميل ❌\nالسبب: الرابط خاطئ أو الملف أكبر من 50MB أو حدث خطأ داخلي.", user_id, status_message_id)
        except Exception:
            pass


@bot.message_handler(commands=['start'])
def start(message):
    user_id = message.from_user.id
    if not check_subscription(user_id):
        markup = types.InlineKeyboardMarkup()
        btn = types.InlineKeyboardButton("انضم للقناة 🔒", url=f"https://t.me/{CHANNEL_USERNAME[1:]}")
        markup.add(btn)
        bot.send_message(user_id, f"اشترك في القناة أول عشان تستخدم البوت 👇\n{CHANNEL_USERNAME}", reply_markup=markup)
        return
    bot.send_message(user_id, "أرسل رابط الفيديو/الصورة وبحمله ليك ✅")


@bot.message_handler(func=lambda m: True)
def download_handler(message):
    user_id = message.from_user.id
    if not check_subscription(user_id):
        bot.reply_to(message, "اشترك في القناة أول")
        return
    url = message.text.strip()
    if not url.startswith('http'):
        bot.reply_to(message, "أرسل رابط صحيح")
        return

    # Immediate quick response so handler returns fast
    status_msg = bot.reply_to(message, "تم استلام طلبك — سيتم التحميل في الخلفية ⏳")
    # Submit background task
    executor.submit(partial(worker_process, user_id, url, status_msg.message_id))


if __name__ == '__main__':
    print("البوت شغال...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)
