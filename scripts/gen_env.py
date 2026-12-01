"""Gera um .env a partir do .env.example com segredos aleatórios.

Uso:  python scripts/gen_env.py [--output .env] [--force]
Nunca sobrescreve um .env existente sem --force (perderia acesso aos dados já cifrados).
"""

import argparse
import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEX_SECRETS = [
    "POSTGRES_SUPERUSER_PASSWORD",
    "PROMOFACIL_OWNER_PASSWORD",
    "PROMOFACIL_APP_PASSWORD",
    "N8N_DB_PASSWORD",
    "REDIS_PASSWORD",
    "N8N_ENCRYPTION_KEY",
    "JWT_SECRET",
    "WHATSAPP_SERVICE_TOKEN",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / ".env"))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    out = Path(args.output)
    if out.exists() and not args.force:
        print(f"{out} já existe; use --force para sobrescrever", file=sys.stderr)
        return 1

    values = {k: secrets.token_hex(32) for k in HEX_SECRETS}
    values["CREDENTIALS_ENCRYPTION_KEYS"] = "1:" + base64.b64encode(os.urandom(32)).decode()
    values["CREDENTIALS_ENCRYPTION_ACTIVE_VERSION"] = "1"

    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0]
        if "=" in line and not line.startswith("#") and key in values:
            line = f"{key}={values[key]}"
        lines.append(line)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"gerado {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
