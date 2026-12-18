"""Initialize or upgrade a local .env file from .env.example without inventing external credentials or user passwords."""

from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parent
env_path = ROOT / ".env"
example_path = ROOT / ".env.example"

if not example_path.exists():
    raise SystemExit("Missing .env.example")

if not env_path.exists():
    db_pw = secrets.token_hex(20)
    content = example_path.read_text(encoding="utf8")
    content = content.replace("DB_PASSWORD=", f"DB_PASSWORD={db_pw}", 1)
    content = content.replace("CHANGE_ME", db_pw, 1)
    env_path.write_text(content, encoding="utf8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    print("Created .env from .env.example with a generated DB_PASSWORD.")
else:
    existing_lines = env_path.read_text(encoding="utf8").splitlines()
    existing_keys = {
        line.split("=", 1)[0].strip()
        for line in existing_lines
        if "=" in line and not line.lstrip().startswith("#")
    }
    if "DATABASE_URL" not in existing_keys:
        existing_pw = next(
            (
                line.split("=", 1)[1].strip()
                for line in existing_lines
                if line.startswith("DB_PASSWORD=")
            ),
            "",
        ) or secrets.token_hex(20)
        additions = []
        for line in example_path.read_text(encoding="utf8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k = line.split("=", 1)[0].strip()
                if k not in existing_keys:
                    line = line.replace("CHANGE_ME", existing_pw).replace("DB_PASSWORD=", f"DB_PASSWORD={existing_pw}")
                    additions.append(line)
        if additions:
            env_path.write_text("\n".join(existing_lines + additions) + "\n", encoding="utf8")
            print(f"Updated .env with {len(additions)} pilot configuration key(s).")
        else:
            print("Kept existing .env.")
    else:
        print("Kept existing .env.")

print("Next steps:")
print("  1. Ensure PostgreSQL with PostGIS is running and DATABASE_URL is set in .env.")
print("  2. Run: python -m api.migrate")
print("  3. Run: python -m api.cli bootstrap-admin")
