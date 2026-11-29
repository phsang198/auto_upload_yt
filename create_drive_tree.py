import os
import re
import sys
from collections import deque

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DRIVE_ROOT_NAME = "VIDEO"
LOCAL_ROOT = r"F:\VIDEO"
CLIENT_SECRETS_FILE = os.path.join(
    SCRIPT_DIR,
    "client_secret_971992038671-k5sudhb3v405vtes6ck6s0c2najsk7n0.apps.googleusercontent.com.json",
)
TOKEN_FILE = os.path.join(SCRIPT_DIR, "token_drive_tree.json")
LEGACY_TOKEN_FILE = os.path.join(SCRIPT_DIR, "token_drive_youtube.json")

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def get_credentials():
    credentials = None
    for token_path in (TOKEN_FILE, LEGACY_TOKEN_FILE):
        if os.path.exists(token_path):
            candidate = Credentials.from_authorized_user_file(token_path, SCOPES)
            if candidate.has_scopes(SCOPES):
                credentials = candidate
                break

    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())

    if (
        not credentials
        or not credentials.valid
        or not credentials.has_scopes(SCOPES)
    ):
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


def list_child_folders(drive, parent_id):
    folders = []
    page_token = None
    while True:
        response = drive.files().list(
            q=(
                f"'{parent_id}' in parents and "
                f"mimeType = '{FOLDER_MIME_TYPE}' and trashed = false"
            ),
            fields="nextPageToken,files(id,name)",
            pageSize=1000,
            pageToken=page_token,
        ).execute()
        folders.extend(response.get("files", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            return folders


def find_drive_root(drive):
    escaped_name = DRIVE_ROOT_NAME.replace("\\", "\\\\").replace("'", "\\'")
    response = drive.files().list(
        q=(
            f"'root' in parents and name = '{escaped_name}' and "
            f"mimeType = '{FOLDER_MIME_TYPE}' and trashed = false"
        ),
        fields="files(id,name)",
        pageSize=100,
    ).execute()
    matches = response.get("files", [])
    if not matches:
        raise FileNotFoundError(
            f"Không tìm thấy thư mục My Drive/{DRIVE_ROOT_NAME}."
        )
    if len(matches) > 1:
        raise RuntimeError(
            f"My Drive có nhiều thư mục tên '{DRIVE_ROOT_NAME}'; "
            "hãy chọn thư mục bằng ID để tránh tạo nhầm cây."
        )
    return matches[0]


def safe_folder_name(name):
    result = INVALID_WINDOWS_CHARS.sub("_", name).rstrip(" .")
    if not result:
        result = "_"
    if result.split(".", 1)[0].upper() in RESERVED_WINDOWS_NAMES:
        result = f"_{result}"
    return result


def create_local_tree(drive, root_folder, local_root):
    created_count = 0
    existing_count = 0
    root_path = local_root
    if os.path.isdir(root_path):
        existing_count += 1
    else:
        os.makedirs(root_path, exist_ok=True)
        created_count += 1

    pending = deque([(root_folder["id"], root_path)])
    while pending:
        drive_parent_id, local_parent_path = pending.popleft()
        children = sorted(
            list_child_folders(drive, drive_parent_id),
            key=lambda item: (item["name"].casefold(), item["id"]),
        )
        used_names = {}

        for child in children:
            local_name = safe_folder_name(child["name"])
            if local_name.casefold() in used_names:
                local_name = f"{local_name} [{child['id'][:8]}]"
            used_names[local_name.casefold()] = child["id"]

            child_path = os.path.join(local_parent_path, local_name)
            if os.path.isdir(child_path):
                existing_count += 1
            else:
                os.makedirs(child_path, exist_ok=True)
                created_count += 1
            pending.append((child["id"], child_path))
            print(os.path.relpath(child_path, local_root))

    return root_path, created_count, existing_count


def main():
    credentials = get_credentials()
    drive = build("drive", "v3", credentials=credentials, cache_discovery=False)
    root_folder = find_drive_root(drive)
    root_path, created_count, existing_count = create_local_tree(
        drive, root_folder, LOCAL_ROOT
    )
    print(f"\nĐã tạo cây thư mục tại: {root_path}")
    print(f"Thư mục mới tạo: {created_count}; đã có sẵn: {existing_count}")
    print("Chỉ tạo thư mục; không tải, chép, sửa hoặc xóa file nào.")


if __name__ == "__main__":
    main()
