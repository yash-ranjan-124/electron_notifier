"""Setup commands.

python -m app.cli create-platform-admin --email you@example.com --name "Your Name"
python -m app.cli seed-demo
python -m app.cli generate-keys
python -m app.cli export-organization --organization acme --out ./acme-export
python -m app.cli delete-organization --organization acme
"""

import argparse
import asyncio
import getpass
import secrets
import sys
from pathlib import Path

from pymongo.errors import DuplicateKeyError

from app.channels.web_push import encode
from app.core.config import get_settings
from app.core.resources import open_resources
from app.core.security import hash_password
from app.models.organization import Organization
from app.models.user import Role
from app.services.organizations import create_organization
from app.services.privacy import delete_organization, export_organization

DEMO_PASSWORD = "demo-password"  # noqa: S105


async def _create(slug: str, org_name: str, name: str, email: str, password: str) -> None:
    async with open_resources(get_settings()) as resources:
        await resources.init_models()
        try:
            await create_organization(
                resources.mongo,
                name=org_name,
                slug=slug,
                timezone="UTC",
                admin_name=name,
                admin_email=email,
                admin_role=Role.PLATFORM_ADMIN,
                password_hash=await hash_password(password),
            )
        except DuplicateKeyError:
            sys.exit(f"Organization '{slug}' already exists; nothing changed.")
    print(f"Created. Sign in with organization '{slug}' and email {email}")


async def _organization_command(command: str, slug: str, out: str) -> None:
    async with open_resources(get_settings()) as resources:
        await resources.init_models()
        org = await Organization.find_one({"slug": slug.lower()})
        if org is None:
            sys.exit(f"There is no organization '{slug}'.")
        if command == "export-organization":
            for name, count in (await export_organization(org, Path(out))).items():
                print(f"{count:>8}  {name}")
            return
        print(f"This deletes {org.name} and everything in it. It cannot be undone.")
        if input("Type the short name to confirm: ").strip().lower() != org.slug:  # noqa: ASYNC250
            sys.exit("Nothing was deleted.")
        try:
            await delete_organization(org)
        except ValueError as exc:
            sys.exit(str(exc))
        print("Deleted.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-platform-admin", help="create the first administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument("--organization", default="platform", help="short name used to sign in")
    commands.add_parser("seed-demo", help="create a demo organization (not in production)")
    commands.add_parser("generate-keys", help="print private keys for a production .env")
    export = commands.add_parser("export-organization", help="write its data to a folder")
    export.add_argument("--organization", required=True)
    export.add_argument("--out", required=True)
    delete = commands.add_parser("delete-organization", help="delete it and all its data")
    delete.add_argument("--organization", required=True)
    args = parser.parse_args()

    if args.command in ("export-organization", "delete-organization"):
        out = getattr(args, "out", "")
        asyncio.run(_organization_command(args.command, args.organization, out))
        return

    if args.command == "generate-keys":
        print(f"SECRET_KEY={secrets.token_urlsafe(48)}")
        print(f'ENCRYPTION_KEYS=["{secrets.token_urlsafe(48)}"]')
        # Any 32 random bytes are a valid key, except with negligible probability.
        print(f"VAPID_PRIVATE_KEY={encode(secrets.token_bytes(32))}")
        return

    if args.command == "seed-demo":
        if get_settings().is_production:
            sys.exit("seed-demo uses a public password and is disabled in production.")
        asyncio.run(
            _create("demo", "Demo Company", "Demo Admin", "admin@example.com", DEMO_PASSWORD)
        )
        print(f"Password: {DEMO_PASSWORD}")
        return

    password = getpass.getpass("Password (12 characters or more): ")
    if len(password) < 12:
        sys.exit("The password is too short.")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords do not match.")
    asyncio.run(_create(args.organization.lower(), "Platform", args.name, args.email, password))


if __name__ == "__main__":
    main()
