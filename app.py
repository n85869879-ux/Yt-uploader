import base64
import json
import os
import shutil
import tempfile
from flask import Flask, jsonify, render_template, request
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

app = Flask(__name__)

APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()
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


@app.route("/")
def index():
    return render_template("index.html", accounts=ACCOUNTS)


@app.route("/upload", methods=["POST"])
def upload():
    if APP_PASSWORD:
        provided_pw = request.form.get("password", "").strip()
        if provided_pw != APP_PASSWORD:
            return jsonify({"ok": False, "error": "Mali ang password."}), 401

    account_id = request.form.get("account", "").strip()
    if account_id not in ACCOUNTS:
        return jsonify({"ok": False, "error": "Pumili ng valid na account (1-3)."}), 400

    video_file = request.files.get("video")
    if not video_file or not video_file.filename:
        return jsonify({"ok": False, "error": "Walang napiling video file."}), 400

    thumb_file = request.files.get("thumbnail")
    add_thumb = request.form.get("add_thumbnail", "no") == "yes"

    acc = ACCOUNTS[account_id]
    base_dir = os.path.join("accounts", acc["key"])
    caption_raw = read_text_file(os.path.join(base_dir, "Caption.txt"), default="CODM Gameplay")
    title = caption_raw.splitlines()[0].strip()[:100]
    description = read_text_file(
        os.path.join(base_dir, "Description.txt"),
        default="Uploaded via Neon YT Uploader.",
    )
    comment_text = read_text_file(
        os.path.join(base_dir, "Comment.txt"),
        default=DEFAULT_COMMENT,
    )

    tmpdir = tempfile.mkdtemp(prefix="yt_web_")
    try:
        video_ext = os.path.splitext(video_file.filename)[1] or ".mp4"
        video_path = os.path.join(tmpdir, f"upload{video_ext}")
        video_file.save(video_path)

        thumb_path = None
        if add_thumb and thumb_file and thumb_file.filename:
            thumb_ext = os.path.splitext(thumb_file.filename)[1] or ".jpg"
            thumb_path = os.path.join(tmpdir, f"thumb{thumb_ext}")
            thumb_file.save(thumb_path)

        youtube = get_youtube_service(acc)
        body = {
            "snippet": {"title": title, "description": description, "categoryId": "20"},
            "status": {"privacyStatus": PRIVACY_STATUS},
        }
        media = MediaFileUpload(video_path, chunksize=CHUNK_SIZE, resumable=True)
        yt_request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

        response = None
        while response is None:
            _, response = yt_request.next_chunk()

        video_id = response["id"]

        thumb_status = "Skipped"
        if thumb_path and os.path.exists(thumb_path):
            try:
                youtube.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(thumb_path, resumable=True),
                ).execute()
                thumb_status = "Uploaded"
            except Exception as e:
                thumb_status = f"Failed ({e})"

        comment_status = "Posted"
        try:
            youtube.commentThreads().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                    }
                },
            ).execute()
        except Exception as e:
            comment_status = f"Failed ({e})"

        return jsonify({
            "ok": True,
            "account": acc["email"],
            "title": title,
            "video_id": video_id,
            "link": f"https://youtu.be/{video_id}",
            "thumbnail": thumb_status,
            "comment": comment_status,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    app.run(host="0.0.0.0", port=port)
