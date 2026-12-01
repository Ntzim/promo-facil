"""CLI administrativa.

    python -m app.cli bootstrap --tenant-name "Minha Operação" --slug minha-operacao \\
        --email voce@exemplo.com --full-name "Seu Nome" [--plan business]
    python -m app.cli generate-key

A senha do bootstrap vem de PF_BOOTSTRAP_PASSWORD ou é pedida no terminal (sem eco).
Nunca passe senha como argumento: ela ficaria no histórico do shell.
"""

import argparse
import getpass
import os
import sys

from app.api.deps import RequestMeta
from app.api.errors import ApiError
from app.core.crypto import generate_key_b64
from app.db.session import get_sessionmaker
from app.services.auth import register_tenant


def _bootstrap(args: argparse.Namespace) -> int:
    password = os.environ.get("PF_BOOTSTRAP_PASSWORD") or getpass.getpass("Senha do owner: ")
    with get_sessionmaker()() as session:
        try:
            tenant, user = register_tenant(
                session, tenant_name=args.tenant_name, slug=args.slug, email=args.email,
                full_name=args.full_name, password=password, plan_code=args.plan,
                meta=RequestMeta(request_id="cli-bootstrap", ip_hash=None),
            )
        except ApiError as exc:
            print(f"erro: {exc.code}: {exc.message}", file=sys.stderr)
            return 1
    print(f"tenant criado: {tenant.slug} ({tenant.id}); owner: {user.email}")
    return 0


def _generate_key(_: argparse.Namespace) -> int:
    print(generate_key_b64())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("bootstrap", help="cria um tenant e seu usuário owner")
    b.add_argument("--tenant-name", required=True)
    b.add_argument("--slug", required=True)
    b.add_argument("--email", required=True)
    b.add_argument("--full-name", required=True)
    b.add_argument("--plan", default="business", choices=["starter", "pro", "business"])
    b.set_defaults(func=_bootstrap)

    g = sub.add_parser("generate-key", help="gera chave AES-256 (base64) para credenciais")
    g.set_defaults(func=_generate_key)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
