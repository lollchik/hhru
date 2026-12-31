"""Build exactly one standalone command listener or one notification worker."""
import argparse
from pathlib import Path
import zipfile


def build(path, *, notifications):
    src = Path(__file__).resolve().parents[1] / "src" / "hhru_bot"
    modules = ("command_service", "telegram_local", "profile_hub", "daily_tables",
               "incident_check", "reply_flow", "reply_actions", "inbox_scope", "inbox_transport",
               "inbox_format", "inbox_contact", "work_discovery")
    if notifications:
        modules += ("direct_events", "notification_worker")
    entry = "notification_worker" if notifications else "command_service"
    args = ["--notify-once"] if notifications else []
    launcher = f"""import sys
if sys.argv[1:] not in ({args!r}, ["--check"]):
    raise SystemExit(2)
from hhru_bot.{entry} import main
if sys.argv[1:] == ["--check"]:
    print("{entry}")
    raise SystemExit(0)
try:
    main()
except Exception:
    raise SystemExit("{entry}_stopped") from None
"""
    with zipfile.ZipFile(path, "x") as archive:
        archive.writestr("hhru_bot/__init__.py", "")
        archive.writestr("__main__.py", launcher)
        for module in modules:
            archive.writestr(f"hhru_bot/{module}.py", (src / f"{module}.py").read_bytes())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--notifications", action="store_true")
    options = cli.parse_args()
    build(options.out, notifications=options.notifications)
