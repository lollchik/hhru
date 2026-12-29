"""Optional POSIX interactive helpers. No site navigation or account changes."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import os
import re
import select
import stat
import sys
import time

import yaml
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from .apply.antibot import detect_antibot_on_page

CODE_FORM_TIMEOUT_MS = 15_000


@contextmanager
def plain_context(playwright):
    browser = playwright.chromium.launch(headless=True)
    try:
        context = browser.new_context()
        try:
            yield context
        finally:
            context.close()
    finally:
        browser.close()


class LoginStop(RuntimeError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def terminal_input(page, timeout_seconds):
    import termios
    if not sys.stdin.isatty():
        raise RuntimeError("Нужен интерактивный терминал")
    old = termios.tcgetattr(sys.stdin)
    hidden = old.copy()
    hidden[3] &= ~termios.ECHO
    deadline = time.monotonic() + timeout_seconds
    try:
        termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, hidden)
        print(f"Введите одноразовый код (таймаут {timeout_seconds} сек):", flush=True)
        while time.monotonic() < deadline:
            _raise_for_captcha_or_timeout(page)
            if select.select([sys.stdin], [], [], 0.4)[0]:
                code = sys.stdin.readline().strip()
                if not code:
                    raise LoginStop("cancelled", "Вход отменён")
                return code
        raise LoginStop("timeout", "Время ввода истекло")
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSAFLUSH, old)
        print()


def _raise_for_captcha_or_timeout(page) -> None:
    if getattr(page, "_login_refused", False):
        raise LoginStop("refused", "Сервис отказал во входе, повторов не будет")
    # (#1006) Капча подтверждается только узкими маркерами #344 (видимый
    # [data-qa='captcha'] / account-captcha-* / vendor-виджеты, URL-сегмент),
    # а не подстрокой в inner_text всего body: слово «капча» в любом
    # нерелевантном блоке страницы давало ложный отказ входа.
    try:
        detection = detect_antibot_on_page(page)
    except (PlaywrightError, PlaywrightTimeoutError) as exc:
        raise RuntimeError("Не удалось дождаться ответа hh.ru; вход отменён") from exc
    if detection is not None:
        raise LoginStop("captcha", "hh.ru требует капчу; сессия не сохранена")


def _wait_for_one_visible(locator, name: str) -> None:
    """Wait for SPA hydration, then require one unambiguous control."""
    try:
        locator.first.wait_for(state="visible", timeout=CODE_FORM_TIMEOUT_MS)
    except (PlaywrightError, PlaywrightTimeoutError) as exc:
        raise RuntimeError(f"{name} не отрисовался") from exc
    if locator.count() != 1:
        raise LoginStop("unknown_form", f"{name} не подтверждён")


def private_login(directory: Path) -> str:
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError
    with os.fdopen(os.open(directory / "login.yaml", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError
        data = yaml.safe_load(f)
    phone = data["login_phone"]
    if not isinstance(phone, str) or not re.fullmatch(r"\+7[0-9]{10}", phone):
        raise ValueError
    return phone



def record(directory, stage, result):
    if stage not in ("browser", "navigation", "login_form", "phone_form", "request_code",
                     "code_form", "terminal", "verification", "save"):
        raise ValueError("invalid_stage")
    if result not in ("started", "success", "timeout", "refused", "captcha", "unknown_form",
                      "cancelled", "browser_error", "io_error", "unknown"):
        raise ValueError("invalid_reason")
    if directory.is_symlink() or directory.stat().st_uid!=os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError("private_directory_required")
    flags=os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW|os.O_NONBLOCK
    fd=os.open(directory/"login-code.log",flags,0o600)
    try:
        info=os.fstat(fd)
        if (info.st_mode!=stat.S_IFREG|0o600 or info.st_uid!=os.getuid() or info.st_nlink!=1):
            raise ValueError("private_log_required")
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        os.write(fd,f"{stamp} {stage} {result}\n".encode())
    finally:
        os.close(fd)
