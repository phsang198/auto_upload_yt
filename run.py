import json
import mimetypes
import os
import shutil
import subprocess
import sys

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from natsort import natsorted

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

# ================= CẤU HÌNH =================
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = r"D:\MINH\auto_upload_yt\VIDEO\ThS"       # Mỗi thư mục con có thể chứa một hoặc nhiều clip
TEMP_WORK_DIR = r"D:\MINH\auto_upload_yt\temp_work"
LOG_FILE = os.path.join(SCRIPT_DIR, "yt_upload_log.json")

CLIENT_SECRETS_FILE = os.path.join(
    SCRIPT_DIR,
    "client_secret_971992038671-k5sudhb3v405vtes6ck6s0c2najsk7n0.apps.googleusercontent.com.json",
)
TOKEN_FILE = os.path.join(SCRIPT_DIR, "token_youtube_upload.json")
LEGACY_TOKEN_FILE = os.path.join(SCRIPT_DIR, "token_drive_youtube.json")
FFMPEG_BIN = "ffmpeg"

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv"}
PRIVACY_STATUS = "unlisted"  # "private", "unlisted", hoặc "public"
DRY_RUN = False # Đổi thành False sau khi kiểm tra danh sách
# ============================================

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
UPLOAD_CHUNK_SIZE = 32 * 1024 * 1024


def get_youtube_credentials():
    credentials = None
    for token_path in (TOKEN_FILE, LEGACY_TOKEN_FILE):
        if os.path.exists(token_path):
            candidate = Credentials.from_authorized_user_file(token_path, SCOPES)
            if candidate.has_scopes(SCOPES):
                credentials = candidate
                break

    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())

    if not credentials or not credentials.valid or not credentials.has_scopes(SCOPES):
        if not os.path.isfile(CLIENT_SECRETS_FILE):
            raise FileNotFoundError(
                f"Không tìm thấy OAuth client secrets: {CLIENT_SECRETS_FILE}"
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            CLIENT_SECRETS_FILE, SCOPES
        )
        credentials = flow.run_local_server(
            port=8080, prompt="select_account consent"
        )

    with open(TOKEN_FILE, "w", encoding="utf-8") as token_file:
        token_file.write(credentials.to_json())
    return credentials


def clean_title(text, max_len=100):
    return text.replace("<", "").replace(">", "").strip()[:max_len]


def load_log():
    if not os.path.exists(LOG_FILE):
        return {"uploaded_folders": {}}

    with open(LOG_FILE, "r", encoding="utf-8") as log_file:
        data = json.load(log_file)
    if not isinstance(data, dict) or not isinstance(
        data.get("uploaded_folders", {}), dict
    ):
        raise ValueError(f"Log không đúng định dạng: {LOG_FILE}")
    data.setdefault("uploaded_folders", {})
    return data


def save_log(log_data):
    with open(LOG_FILE, "w", encoding="utf-8") as log_file:
        json.dump(log_data, log_file, ensure_ascii=False, indent=2)


def find_video_groups(base_dir):
    groups = []
    for current_dir, subdirs, filenames in os.walk(base_dir):
        subdirs[:] = natsorted(subdirs)
        videos = natsorted(
            [
                os.path.join(current_dir, filename)
                for filename in filenames
                if os.path.splitext(filename)[1].lower() in VIDEO_EXTS
            ]
        )
        if videos:
            relative_dir = os.path.relpath(current_dir, base_dir)
            title = (
                os.path.basename(base_dir)
                if relative_dir == "."
                else relative_dir.replace(os.sep, " - ")
            )
            groups.append((relative_dir, title, videos))
    return groups


def _build_concat_list(video_paths, list_path):
    with open(list_path, "w", encoding="utf-8", newline="\n") as input_list:
        for video_path in video_paths:
            ffmpeg_path = os.path.abspath(video_path).replace("\\", "/")
            escaped_path = ffmpeg_path.replace("'", "'\\''")
            input_list.write(f"file '{escaped_path}'\n")


def merge_videos_ffmpeg(video_paths, output_path):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    list_path = os.path.join(TEMP_WORK_DIR, "inputs.txt")
    try:
        _build_concat_list(video_paths, list_path)

        # Bước 1: Ghép siêu nhanh giữ nguyên codec gốc (phù hợp khi các clip cùng chuẩn)
        copy_cmd = [
            FFMPEG_BIN,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            list_path,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            output_path,
        ]
        try:
            subprocess.run(copy_cmd, check=True)
            return
        except subprocess.CalledProcessError:
            print("   Ghép nhanh (-c copy) không thành công, chuyển sang re-encode...")
            if os.path.exists(output_path):
                os.remove(output_path)

        # Bước 2: Dự phòng re-encode nếu các clip khác codec/fps/âm thanh
        encode_cmd = [
            FFMPEG_BIN,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            list_path,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            output_path,
        ]
        subprocess.run(encode_cmd, check=True)
    finally:
        cleanup_temp(list_path)


def upload_video(youtube, file_path, title, description):
    media = MediaFileUpload(
        file_path,
        mimetype="video/mp4"
        if file_path.lower().endswith(".mp4")
        else mimetypes.guess_type(file_path)[0] or "application/octet-stream",
        chunksize=UPLOAD_CHUNK_SIZE,
        resumable=True,
    )
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": clean_title(title),
                "description": description,
            },
            "status": {
                "privacyStatus": PRIVACY_STATUS,
                "selfDeclaredMadeForKids": False,
            },
        },
        media_body=media,
    )
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"   Tiến độ upload '{title}': {int(status.progress() * 100)}%")
    return response["id"]


def cleanup_temp(file_path):
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
            print(f"   Đã xóa file tạm: {file_path}")
        except OSError as error:
            print(f"   [CẢNH BÁO] Không xóa được file tạm '{file_path}': {error}")


def run(dry_run=None):
    if dry_run is None:
        dry_run = DRY_RUN
    if not os.path.isdir(BASE_DIR):
        raise FileNotFoundError(f"Không tìm thấy thư mục video trên PC: {BASE_DIR}")

    groups = find_video_groups(BASE_DIR)
    print(
        f"Tìm thấy {len(groups)} thư mục có video trong '{BASE_DIR}' "
        f"(DRY_RUN={dry_run})"
    )
    if not groups:
        print("Chưa có video thuộc định dạng hỗ trợ trong cây thư mục.")
        return

    log_data = load_log()
    pending_groups = [
        group
        for group in groups
        if group[0] not in log_data["uploaded_folders"]
    ]
    for relative_dir, title, videos in groups:
        if relative_dir in log_data["uploaded_folders"]:
            print(f"[ĐÃ LÊN] '{relative_dir}' -> bỏ qua")
            continue
        action = "upload trực tiếp" if len(videos) == 1 else f"ghép {len(videos)} clip"
        print(f"[{action.upper()}] '{relative_dir}' -> tiêu đề '{clean_title(title)}'")
        if dry_run:
            for index, video_path in enumerate(videos, 1):
                size_mb = os.path.getsize(video_path) / (1024 ** 2)
                print(
                    f"   Phần {index}: {os.path.basename(video_path)} "
                    f"({size_mb:.1f} MB)"
                )

    if dry_run:
        print("\nDry-run: chưa đăng nhập hoặc upload video nào.")
        return

    credentials = get_youtube_credentials()
    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    os.makedirs(TEMP_WORK_DIR, exist_ok=True)
    free_gb = shutil.disk_usage(TEMP_WORK_DIR).free / (1024 ** 3)
    print(f"Dung lượng trống cho file ghép: {free_gb:.2f} GB")

    for relative_dir, title, videos in pending_groups:
        merged_file = os.path.join(TEMP_WORK_DIR, "current_merged.mp4")
        created_merged = len(videos) > 1
        try:
            if created_merged:
                if not shutil.which(FFMPEG_BIN):
                    raise FileNotFoundError(
                        f"Không tìm thấy FFmpeg '{FFMPEG_BIN}' trong PATH."
                    )
                print(f"   Đang ghép {len(videos)} clip trong '{relative_dir}'...")
                merge_videos_ffmpeg(videos, merged_file)
                source_path = merged_file
                description = "Các phần video:\n" + "\n".join(
                    os.path.basename(path) for path in videos
                )
            else:
                source_path = videos[0]
                description = f"File nguồn: {os.path.basename(source_path)}"

            video_id = upload_video(youtube, source_path, title, description)
            log_data["uploaded_folders"][relative_dir] = {
                "video_id": video_id,
                "title": clean_title(title),
                "parts_count": len(videos),
            }
            save_log(log_data)
            print(f"   Thành công: https://youtu.be/{video_id}")
        except (HttpError, OSError, subprocess.CalledProcessError) as error:
            print(f"   [LỖI] '{relative_dir}' thất bại: {error}")
            if isinstance(error, HttpError) and "quotaExceeded" in str(error):
                print("   Đã hết quota YouTube API hôm nay. Dừng upload.")
                return
        finally:
            if created_merged:
                cleanup_temp(merged_file)


if __name__ == "__main__":
    run()
