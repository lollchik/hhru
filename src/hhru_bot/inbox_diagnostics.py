"""One sequential collector per process. Persist only allowlisted metadata."""
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from playwright.sync_api import TimeoutError as BrowserTimeout

STAGES={"setup","browser","owner","navigation","heading","list","widget","sample","storage"}
CODES={"unknown","identity","login","challenge","blocked","http_401","http_403","http_429",
       "navigation","unexpected_initial_state","unexpected_dialogue","unstable_window",
       "unconfirmed_window","badge_changed","not_list","timeout","sqlite_busy","provenance"}
_stage="setup"
_signal=None


def begin():
    global _signal
    _signal=None
    stage("setup")


def stage(value):
    global _stage
    _stage=value if value in STAGES else "setup"


def signal(code):
    global _signal
    if not _signal:
        _signal=code if code in CODES else "unknown"


def classify(exc):
    if _signal:
        return _signal
    if isinstance(exc,(BrowserTimeout,TimeoutError)):
        return "timeout"
    if (_stage=="storage" and isinstance(exc,sqlite3.OperationalError)
            and getattr(exc,"sqlite_errorcode",None) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED)):
        return "sqlite_busy"
    if type(exc) is ValueError and len(exc.args)==1 and type(exc.args[0]) is str:
        value=exc.args[0]
        if value in CODES and value!="sqlite_busy":
            return value
    return "unknown"


def write(path,record):
    with tempfile.NamedTemporaryFile(dir=path.parent,mode="w",delete=False) as f:
        json.dump(record,f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def failure(root,exc):
    now=int(time.time())
    reason=classify(exc)
    retry=root/"discovery.retry"
    delayed=reason=="sqlite_busy" and not retry.exists()
    record=dict(utc=now,stage=_stage,reason=reason,action="backoff" if delayed else "halt")
    write(root/"discovery-failure.json",record)
    if delayed:
        write(retry,{"after":now+600})
    return record


def waiting(root):
    retry=root/"discovery.retry"
    return retry.exists() and time.time()<json.loads(retry.read_text())["after"]


def complete(root):
    (root/"discovery.retry").unlink(missing_ok=True)
