
import logging
import os
import asyncio
import yt_dlp
import psycopg2
import time
from telegram import Update
from telegram.ext import ApplicationBuilder, ContextTypes, CommandHandler, MessageHandler, filters

# Enable logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
DATABASE_URL = os.environ.get("DATABASE_URL")

if not TOKEN:
    logging.error("TELEGRAM_BOT_TOKEN not set. Exiting.")
    # We exit here, but maybe we should wait for it to appear?
    # In a container environment, variables are set at launch.
    exit(1)

if not DATABASE_URL:
    logging.error("DATABASE_URL not set")
    exit(1)

# DB Helper
def get_db_connection():
    return psycopg2.connect(DATABASE_URL)

def log_download(user_id, url, title, status="pending"):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO downloads (telegram_user_id, video_url, title, status) VALUES (%s, %s, %s, %s) RETURNING id",
        (str(user_id), url, title, status)
    )
    download_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return download_id

def update_download_status(download_id, status, file_path=None):
    conn = get_db_connection()
    cur = conn.cursor()
    if file_path:
        cur.execute(
            "UPDATE downloads SET status = %s, file_path = %s WHERE id = %s",
            (status, file_path, download_id)
        )
    else:
        cur.execute(
            "UPDATE downloads SET status = %s WHERE id = %s",
            (status, download_id)
        )
    conn.commit()
    cur.close()
    conn.close()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(chat_id=update.effective_chat.id, text="Send me a video link (YouTube, TikTok, etc.) and I'll download it for you!")

async def download_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text
    user_id = update.effective_user.id
    
    # Basic URL validation
    if not url.startswith("http"):
        await update.message.reply_text("That doesn't look like a valid URL.")
        return

    await update.message.reply_text(f"Processing: {url}...")
    
    download_id = log_download(user_id, url, "Unknown Title")
    
    try:
        ydl_opts = {
            'format': 'best[ext=mp4]/best',
            'outtmpl': f'downloads/%(id)s.%(ext)s',
            'quiet': True,
            'max_filesize': 50 * 1024 * 1024, # Limit to 50MB for Telegram
        }
        
        info_dict = None
        file_path = None
        
        # Run blocking yt-dlp in executor
        loop = asyncio.get_event_loop()
        
        def run_yt_dlp():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                return info, ydl.prepare_filename(info)

        update_download_status(download_id, "downloading")
        info_dict, file_path = await loop.run_in_executor(None, run_yt_dlp)
        
        title = info_dict.get('title', 'Video')
        
        update_download_status(download_id, "completed", file_path)
        
        await update.message.reply_text(f"Downloaded: {title}\nSending file...")
        
        # Check file size
        file_size = os.path.getsize(file_path)
        if file_size > 50 * 1024 * 1024:
             await update.message.reply_text("File is too large for Telegram bot API (over 50MB).")
        else:
            with open(file_path, 'rb') as video_file:
                await context.bot.send_video(chat_id=update.effective_chat.id, video=video_file, caption=title)
        
        # Cleanup
        os.remove(file_path)

    except Exception as e:
        logging.error(f"Error downloading {url}: {e}")
        update_download_status(download_id, "failed")
        await update.message.reply_text(f"Failed to download video: {str(e)}")

if __name__ == '__main__':
    # Create downloads directory
    if not os.path.exists('downloads'):
        os.makedirs('downloads')
        
    application = ApplicationBuilder().token(TOKEN).build()
    
    start_handler = CommandHandler('start', start)
    message_handler = MessageHandler(filters.TEXT & (~filters.COMMAND), download_video)
    
    application.add_handler(start_handler)
    application.add_handler(message_handler)
    
    logging.info("Bot is polling...")
    application.run_polling()
