import asyncio
import base64
import json
import os
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_USER_ID = int(os.environ.get("ALLOWED_USER_ID", "0"))
PRIVACY_STATUS = "public"
CHUNK_SIZE = 5 * 1024 * 1024

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

ACCOUNTS = {
    "1": {"key": "gastgos", "email": "gastgos98@gmail.com", "env_token": "TOKEN_GASTGOS_JSON"},
    "2": {"key": "choi", "email": "choi92004@gmail.com", "env_token": "TOKEN_CHOI_JSON"},
    "3": {"key": "zafpatlem", "email": "zafpatlem@gmail.com", "env_token": "TOKEN_ZAFPATLEM_JSON"},
}

DEFAULT_COMMENT = """JOIN OUR MAIN CHANNEL
https://t.me/KazeMainChannel

INQUIRIES / BUY CODM MOD
https://t.me/KAZEHAYAMODZ"""


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        pass


def start_health_server():
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def read_text_file(path, default=""):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = f.read().strip()
            if data:
                return data
    return default


def load_json_from_env(env_name):
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        raise RuntimeError(f"Missing env var: {env_name}")
    if raw.lstrip().startswith("{"):
        return json.loads(raw)
    return json.loads(base64.b64decode(raw).decode("utf-8"))


def get_youtube_service(account_cfg):
    client_info = load_json_from_env("CLIENT_SECRET_JSON")
    token_info = load_json_from_env(account_cfg["env_token"])

    creds = Credentials.from_authorized_user_info(token_info, SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())

    client_cfg = client_info.get("installed") or client_info.get("web")
    if client_cfg and not creds.client_id:
        creds = Credentials(
            token=creds.token,
            refresh_token=creds.refresh_token,
            token_uri=client_cfg["token_uri"],
            client_id=client_cfg["client_id"],
            client_secret=client_cfg["client_secret"],
            scopes=SCOPES,
        )
    return build("youtube", "v3", credentials=creds)


def make_bar(pct, bar_len=20):
    filled = int(bar_len * pct / 100)
    return "█" * filled + "░" * (bar_len - filled)


def cleanup_pending(context: ContextTypes.DEFAULT_TYPE):
    pending = context.user_data.pop("pending_upload", None)
    if pending and pending.get("tmpdir") and os.path.exists(pending["tmpdir"]):
        shutil.rmtree(pending["tmpdir"], ignore_errors=True)


async def is_authorized(update: Update) -> bool:
    user_id = update.effective_user.id if update.effective_user else 0
    if ALLOWED_USER_ID and user_id != ALLOWED_USER_ID:
        await update.message.reply_text("Unauthorized.")
        return False
    return True


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_authorized(update):
        return

    cleanup_pending(context)
    context.user_data.pop("selected_account", None)
    text = (
        "Hello Kaze Welcome to your YouTube Video uploader bot.\n\n"
        "Available YouTube account:\n\n"
        "1st: gastgos98@gmail.com\n"
        "2nd: choi92004@gmail.com\n"
        "3rd: zafpatlem@gmail.com\n\n"
        "Please select 1-3 to upload video"
    )
    await update.message.reply_text(text)


async def perform_upload(update: Update, context: ContextTypes.DEFAULT_TYPE, pending: dict, thumb_path: str | None):
    acc = ACCOUNTS[pending["choice"]]
    base_dir = os.path.join("accounts", acc["key"])

    caption_raw = read_text_file(os.path.join(base_dir, "Caption.txt"), default="CODM Gameplay")
    title = caption_raw.splitlines()[0].strip()[:100]
    description = read_text_file(
        os.path.join(base_dir, "Description.txt"),
        default="Uploaded via Telegram bot.",
    )
    comment_text = read_text_file(
        os.path.join(base_dir, "Comment.txt"),
        default=DEFAULT_COMMENT,
    )

    status_msg = await update.message.reply_text(
        f"Uploading to {acc['email']}...\n"
        f"Title: {title}\n"
        f"[{make_bar(0)}] 0.0%"
    )

    try:
        youtube = get_youtube_service(acc)
        body = {
            "snippet": {"title": title, "description": description, "categoryId": "20"},
            "status": {"privacyStatus": PRIVACY_STATUS},
        }
        media = MediaFileUpload(pending["video_path"], chunksize=CHUNK_SIZE, resumable=True)
        request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

        loop = asyncio.get_running_loop()
        response = None
        last_pct = -1

        while response is None:
            status, response = await loop.run_in_executor(None, request.next_chunk)
            if status:
                pct = status.progress() * 100
                if int(pct) - last_pct >= 5 or pct >= 99.9:
                    last_pct = int(pct)
                    try:
                        await status_msg.edit_text(
                            f"Uploading to {acc['email']}...\n"
                            f"Title: {title}\n"
                            f"[{make_bar(pct)}] {pct:5.1f}%"
                        )
                    except Exception:
                        pass

        video_id = response["id"]

        thumb_status = "Skipped"
        if thumb_path and os.path.exists(thumb_path):
            try:
                await loop.run_in_executor(
                    None,
                    lambda: youtube.thumbnails()
                    .set(
                        videoId=video_id,
                        media_body=MediaFileUpload(thumb_path, resumable=True),
                    )
                    .execute(),
                )
                thumb_status = "Uploaded"
            except Exception as e:
                thumb_status = f"Failed ({e})"

        comment_status = "Posted"
        try:
            await loop.run_in_executor(
                None,
                lambda: youtube.commentThreads()
                .insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "videoId": video_id,
                            "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                        }
                    },
                )
                .execute(),
            )
        except Exception as e:
            comment_status = f"Failed ({e})"

        await status_msg.edit_text(
            f"Done!\n"
            f"Account: {acc['email']}\n"
            f"Link: https://youtu.be/{video_id}\n"
            f"Thumbnail: {thumb_status}\n"
            f"Auto comment: {comment_status}"
        )
    finally:
        cleanup_pending(context)


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_authorized(update):
        return

    choice_or_ans = (update.message.text or "").strip()
    pending = context.user_data.get("pending_upload")

    # Step 1: Naghihintay ng Y / n para sa thumbnail
    if pending and pending.get("state") == "ask_thumb":
        ans = choice_or_ans.lower()
        if ans == "y":
            pending["state"] = "wait_thumb"
            await update.message.reply_text("Please send your thumbnails")
        elif ans == "n":
            pending["state"] = "uploading"
            await perform_upload(update, context, pending, thumb_path=None)
        else:
            await update.message.reply_text("Type Y or n only.\n\nDo you want to add thumbnails? Y/n")
        return

    # Step 2: Pumipili ng account (1-3)
    if choice_or_ans in ACCOUNTS:
        acc = ACCOUNTS[choice_or_ans]
        context.user_data["selected_account"] = choice_or_ans
        await update.message.reply_text(
            f"Selected: {acc['email']}\n\nPlease send a video to upload."
        )
    else:
        await update.message.reply_text("I-type ang 1, 2, o 3 (o mag /start ulit).")


async def video_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_authorized(update):
        return

    choice = context.user_data.get("selected_account")
    if choice not in ACCOUNTS:
        await update.message.reply_text("Pumili muna ng account (1-3) via /start.")
        return

    tg_file = update.message.video or update.message.document
    if not tg_file:
        await update.message.reply_text("Mag-send ng video file.")
        return

    cleanup_pending(context)

    acc = ACCOUNTS[choice]
    status_msg = await update.message.reply_text(f"Downloading video for {acc['email']}...")

    tmpdir = tempfile.mkdtemp(prefix="yt_bot_")
    video_path = os.path.join(tmpdir, tg_file.file_name or "upload.mp4")
    file_obj = await tg_file.get_file()
    await file_obj.download_to_drive(custom_path=video_path)

    context.user_data["pending_upload"] = {
        "choice": choice,
        "tmpdir": tmpdir,
        "video_path": video_path,
        "state": "ask_thumb",
    }

    await status_msg.edit_text("Do you want to add thumbnails? Y/n")


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_authorized(update):
        return

    pending = context.user_data.get("pending_upload")
    if not pending or pending.get("state") != "wait_thumb":
        await update.message.reply_text("Mag-send muna ng video at piliin ang Y sa thumbnail prompt.")
        return

    thumb_path = None
    if update.message.photo:
        best_photo = update.message.photo[-1]
        thumb_path = os.path.join(pending["tmpdir"], "thumbnail.jpg")
        photo_file = await best_photo.get_file()
        await photo_file.download_to_drive(custom_path=thumb_path)
    elif update.message.document and (update.message.document.mime_type or "").startswith("image/"):
        doc = update.message.document
        ext = os.path.splitext(doc.file_name or "thumbnail.jpg")[1] or ".jpg"
        thumb_path = os.path.join(pending["tmpdir"], f"thumbnail{ext}")
        doc_file = await doc.get_file()
        await doc_file.download_to_drive(custom_path=thumb_path)
    else:
        await update.message.reply_text("Mag-send ng image file para sa thumbnail.")
        return

    pending["state"] = "uploading"
    await perform_upload(update, context, pending, thumb_path=thumb_path)


def main():
    start_health_server()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, video_handler))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, photo_handler))
    app.run_polling()


if __name__ == "__main__":
    main()
