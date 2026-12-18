"""Local operator bootstrap and administration CLI (hidden password input, no defaults)."""

import argparse
from getpass import getpass
import json
import sys
from . import auth, store


def _prompt_password(confirm=True):
    pw = getpass("Password (min 8 chars, hidden): ")
    if len(pw) < 8:
        raise SystemExit("Password must be at least 8 characters.")
    if confirm:
        pw2 = getpass("Confirm password: ")
        if pw != pw2:
            raise SystemExit("Passwords do not match.")
    return pw


def cmd_bootstrap_admin(args):
    username = args.username or input("Admin username: ").strip()
    display = args.display_name or input("Display name: ").strip() or username
    if not username:
        raise SystemExit("Username is required.")
    pw = _prompt_password(confirm=True)
    with store.connect(True) as q:
        existing = q(
            "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND is_active=TRUE"
        ).fetchone()["n"]
        if existing > 0 and not args.allow_additional:
            raise SystemExit("An active admin user already exists. Use create-user or --allow-additional.")
        uid = auth.create_user(
            q, username=username, display_name=display, role="admin", password=pw
        )
    print(f"Created admin user '{username.lower()}' ({uid}).")


def cmd_create_user(args):
    pw = _prompt_password(confirm=True)
    with store.connect(True) as q:
        uid = auth.create_user(
            q,
            username=args.username,
            display_name=args.display_name or args.username,
            role=args.role,
            password=pw,
        )
    print(f"Created {args.role} user '{args.username.lower()}' ({uid}).")


def cmd_grant_incident(args):
    with store.connect(True) as q:
        u = q(
            "SELECT id, role FROM users WHERE username=%s",
            (args.username.strip().lower(),),
        ).fetchone()
        if not u:
            raise SystemExit(f"User not found: {args.username}")
        role = args.role or u["role"]
        if role == "admin":
            role = "command"
        mid = store.new_id("mem")
        q(
            """INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (incident_id, user_id) DO UPDATE SET role=EXCLUDED.role""",
            (mid, args.incident_id, u["id"], role, store.utcnow_iso()),
        )
        store.record_audit(
            q,
            actor_user_id=None,
            actor_role="cli",
            incident_id=args.incident_id,
            action="membership.granted",
            entity_type="incident_membership",
            entity_id=mid,
            details={"username": args.username.lower(), "role": role},
        )
    print(f"Granted {role} access to {args.username.lower()} for incident {args.incident_id}.")


def cmd_revoke_user(args):
    with store.connect(True) as q:
        u = q(
            "SELECT id FROM users WHERE username=%s",
            (args.username.strip().lower(),),
        ).fetchone()
        if not u:
            raise SystemExit(f"User not found: {args.username}")
        now = store.utcnow_iso()
        q("UPDATE users SET is_active=FALSE, updated_at=%s WHERE id=%s", (now, u["id"]))
        q("UPDATE sessions SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL", (now, u["id"]))
        store.record_audit(
            q,
            actor_user_id=None,
            actor_role="cli",
            incident_id=None,
            action="user.revoked",
            entity_type="user",
            entity_id=u["id"],
            details={"username": args.username.lower()},
        )
    print(f"Revoked user '{args.username.lower()}' and terminated active sessions.")


def cmd_export_audit(args):
    with store.connect(False) as q:
        rows = q(
            "SELECT id, actor_user_id, actor_role, incident_id, action, entity_type, entity_id, rationale, details_json, created_at FROM audit_logs ORDER BY created_at DESC LIMIT %s",
            (args.limit,),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        details = json.loads(item.pop("details_json", "{}") or "{}")
        item["details"] = auth.redact_audit_details(details) if args.redacted else details
        out.append(item)
    print(json.dumps(out, indent=2, default=str))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_boot = sub.add_parser("bootstrap-admin", help="Create initial admin operator")
    p_boot.add_argument("--username")
    p_boot.add_argument("--display-name")
    p_boot.add_argument("--allow-additional", action="store_true")
    p_boot.set_defaults(func=cmd_bootstrap_admin)

    p_user = sub.add_parser("create-user", help="Provision staff user")
    p_user.add_argument("--username", required=True)
    p_user.add_argument("--display-name")
    p_user.add_argument("--role", required=True, choices=("admin", "command", "rescue", "resources"))
    p_user.set_defaults(func=cmd_create_user)

    p_grant = sub.add_parser("grant-incident", help="Assign incident membership to a user")
    p_grant.add_argument("--username", required=True)
    p_grant.add_argument("--incident-id", required=True)
    p_grant.add_argument("--role", choices=("command", "rescue", "resources", "observer"))
    p_grant.set_defaults(func=cmd_grant_incident)

    p_rev = sub.add_parser("revoke-user", help="Deactivate a user and revoke sessions")
    p_rev.add_argument("--username", required=True)
    p_rev.set_defaults(func=cmd_revoke_user)

    p_exp = sub.add_parser("export-audit", help="Export audit logs")
    p_exp.add_argument("--redacted", action="store_true", default=True)
    p_exp.add_argument("--limit", type=int, default=200)
    p_exp.set_defaults(func=cmd_export_audit)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
