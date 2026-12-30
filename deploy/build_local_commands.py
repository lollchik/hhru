"""Build the small command listener without packaging the installed application."""
from pathlib import Path
import sys
import zipfile

src = Path(__file__).resolve().parents[1] / "src"/"hhru_bot"
modules = ("notification_worker","command_service","telegram_local","profile_hub","daily_tables","incident_check",
           "reply_flow","inbox_scope","inbox_transport","inbox_format","inbox_contact","work_discovery")
with zipfile.ZipFile(sys.argv[1],"x") as archive:
    archive.writestr("hhru_bot/__init__.py", "")
    archive.writestr("__main__.py", """import sys
if sys.argv[1:] == ["--notify-once"]:
    from hhru_bot.notification_worker import main
elif not sys.argv[1:]:
    from hhru_bot.command_service import main
else:
    raise SystemExit(2)
try:
    main()
except Exception:
    raise SystemExit('command_listener_stopped') from None
""")
    for module in modules:
        archive.writestr(f"hhru_bot/{module}.py",(src/f"{module}.py").read_bytes())
