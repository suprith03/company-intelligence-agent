"""Create a local .env without placing secrets in the shell command history."""

import getpass
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
credentials_path = ROOT / "service-account.json"
env_path = ROOT / ".env"

if not credentials_path.is_file():
    raise SystemExit(
        "Could not find service-account.json in the project folder. "
        "Copy and rename the downloaded Google key first."
    )
if env_path.exists():
    raise SystemExit(".env already exists. This script will not overwrite it.")

try:
    credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError) as exc:
    raise SystemExit(f"Could not read the Google credentials file: {exc}") from exc
if credentials.get("type") != "service_account":
    raise SystemExit("The JSON file does not appear to be a service-account key.")

sheet_id = input("Google Sheet ID: ").strip()
worksheet = input("Worksheet tab name [Sheet1]: ").strip() or "Sheet1"
groq_key = getpass.getpass("Groq API key (input hidden): ").strip()
pipeline_key = getpass.getpass(
    "Choose a pipeline key, at least 12 characters (input hidden): "
).strip()
if not sheet_id or not groq_key or len(pipeline_key) < 12:
    raise SystemExit(
        "Sheet ID and Groq key are required; pipeline key must be at least 12 characters."
    )


def quote(value):
    # Compose reads single-quoted values literally, apart from escaped quotes.
    return "'" + str(value).replace("'", "\\'") + "'"


settings = {
    "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@db:5432/company_intelligence",
    "GOOGLE_SHEET_ID": sheet_id,
    "GOOGLE_WORKSHEET_NAME": worksheet,
    "GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps(credentials, separators=(",", ":")),
    "GOOGLE_SERVICE_ACCOUNT_FILE": "",
    "LLM_PROVIDER": "groq",
    "LLM_API_KEY": groq_key,
    "LLM_MODEL": "",
    "PIPELINE_API_KEY": pipeline_key,
    "ENABLE_INTERNAL_SCHEDULER": "false",
    "SCHEDULE_CRON": "0 */6 * * *",
    "REQUEST_TIMEOUT_SECONDS": "20",
}

fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as env_file:
    for name, value in settings.items():
        env_file.write(f"{name}={quote(value)}\n")

print("Created .env. Keep it private.")
print("Service account:", credentials.get("client_email", "unknown"))
