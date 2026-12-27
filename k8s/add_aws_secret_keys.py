"""Add the RESUME_* keys to the advanced-rag/app-secrets secret without touching existing keys.
Values are never printed, only key names."""
import json
from pathlib import Path

import boto3

SECRET_ID = "advanced-rag/app-secrets"
REGION = "ap-south-1"
ENV_FILE = Path(__file__).resolve().parent.parent / "backend" / ".env"


def env_value(name: str) -> str:
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{name} not found in {ENV_FILE}")


sm = boto3.client("secretsmanager", region_name=REGION)
current = json.loads(sm.get_secret_value(SecretId=SECRET_ID)["SecretString"])
print("Existing keys:", sorted(current))

new = {
    "RESUME_OPENAI_API_KEY": env_value("OPENAI_API_KEY"),
    "RESUME_DATABASE_URL": "postgresql://postgres:postgres@postgres:5432/resume_agent",
    "RESUME_POSTGRES_PASSWORD": "postgres",
}
if all(current.get(k) == v for k, v in new.items()):
    print("RESUME_* keys already up to date, nothing to do.")
else:
    sm.put_secret_value(SecretId=SECRET_ID, SecretString=json.dumps({**current, **new}))
    print("Added/updated:", sorted(new), "(old version kept as AWSPREVIOUS)")
