#!/usr/bin/env python3
"""Download the R750 radar database from the owner's Neoline account.

Usage: NEOLINE_LOGIN=... NEOLINE_PASS=... python3 fetch_neoline.py OUTPUT

Requires openneodb to be installed; it validates the downloaded database.

Runs in public CI logs: credentials, cookies, sessid, download links, server
messages and database contents are never printed.
"""
import html
import http.client
import http.cookiejar
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from openneodb import NeolineDBError, NeolineDBReader

BASE_URL = "https://neoline.ru"
DEVICES_PATH = "/personal/devices/"
FILE_NAME = "X-COP_R750_Baza_GPS.db"
MAX_AGE_DAYS = 7
CAPTCHA_MESSAGE = (
    "Neoline demands a captcha; it is not solved automatically. "
    "Log in with a browser and rerun later"
)


class Session:
    def __init__(self) -> None:
        cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(cookies)
        )
        self.opener.addheaders = [("User-Agent", "openneodb")]

    def request(
        self, path: str, data: dict | None = None, ajax: bool = False
    ) -> tuple[str, bytes]:
        body = urllib.parse.urlencode(data).encode() if data else None
        headers = (
            {"Bx-ajax": "true", "X-Requested-With": "XMLHttpRequest"} if ajax else {}
        )
        request = urllib.request.Request(
            urllib.parse.urljoin(BASE_URL, path), body, headers
        )
        with self.opener.open(request, timeout=60) as response:
            return response.geturl(), response.read()

    def page(self, path: str) -> tuple[str, str]:
        url, body = self.request(path)
        return url, body.decode("utf-8", "replace")


def find(pattern: str, text: str, what: str) -> str:
    match = re.search(pattern, text)
    if not match:
        sys.exit(f"{what} not found on page")
    return match.group(1)


def session_id(page: str) -> str:
    return find(r"bitrix_sessid['\"]\s*:\s*['\"]([0-9a-f]{32})", page, "sessid")


def parse_json(body: bytes) -> dict:
    # The body is not echoed: it may hold account data or the sessid.
    try:
        value = json.loads(body)
    except ValueError:
        if b"captcha" in body.lower():
            sys.exit(CAPTCHA_MESSAGE)
        sys.exit(f"response is not JSON ({len(body)} bytes)")
    if not isinstance(value, dict):
        sys.exit("unexpected JSON response")
    return value


def login(session: Session, user: str, password: str) -> None:
    """A single attempt: retries could lock the account or raise a captcha."""
    _, page = session.page("/auth/")
    position = page.find("authuserphone.enter\\/ajax.php")
    if position < 0:
        sys.exit("login component not found")
    block = page[max(0, position - 3000) : position + 200]

    def parameter(name: str) -> str:
        values = re.findall(rf'"{name}":"((?:[^"\\]|\\.)*)"', block)
        if not values:
            sys.exit(f"login parameter {name} not found")
        return json.loads(f'"{values[-1]}"')

    form = {
        name: parameter(name)
        for name in ("siteId", "template", "parameters", "rand")
    }
    form.update(
        sessid=session_id(page),
        method="authByPassword",
        actionType="AUTH",
        captchaId="",
        captchaCode="",
        otp="",
        confirmType=2,
        confirmValue="",
        ple=user,
        password=password,
    )
    _, body = session.request(parameter("ajaxUrl"), form, ajax=True)
    result = parse_json(body)
    if not result.get("response"):
        if "captcha" in json.dumps(result.get("error")).lower():
            sys.exit(CAPTCHA_MESSAGE)
        sys.exit("login failed; check the credentials or log in with a browser")
    print("login ok")


def download_link(session: Session) -> str:
    url, page = session.page(DEVICES_PATH)
    if DEVICES_PATH not in url:
        sys.exit("devices page redirected elsewhere; is the login still valid?")
    name = r">\s*" + re.escape(FILE_NAME) + r"\s*<"
    rows = [
        row for row in re.split(r'<div class="row"', page) if re.search(name, row)
    ]
    if len(rows) != 1:
        sys.exit(
            f"{FILE_NAME}: expected 1 row, found {len(rows)}; "
            "is the device registered?"
        )
    row = rows[0]
    # While a generated link is active the page shows it instead of the button.
    active = re.search(r'href="(/download/\?f=[0-9a-f]+)"', row)
    if active:
        print("active link reused")
        return active.group(1)
    button = find(r"(<button[^>]*generate-link-btn[^>]*>)", row, "link button")

    def attribute(kind: str) -> str:
        return html.unescape(find(rf'data-{kind}-id="([^"]*)"', button, kind))

    form = {
        "ajax": "Y",
        "action": "generateLink",
        "sessid": session_id(page),
        "productId": attribute("product"),
        "elementId": attribute("element"),
        "serialId": attribute("serial"),
    }
    _, body = session.request(DEVICES_PATH, form, ajax=True)
    result = parse_json(body)
    link = result.get("link")
    if not link:
        sys.exit("no download link in the response")
    print("link generated")
    return link


def check_database(data: bytes, today: date) -> None:
    try:
        result = NeolineDBReader().read(io.BytesIO(data))
    except NeolineDBError as error:
        # The tail names a record value, which belongs to the database.
        reason = str(error).partition(", first is")[0]
        sys.exit(f"invalid database: {reason}")
    created = datetime.strptime(result.date, "%d%m%y").date()
    print(f"{len(data)} bytes, {len(result.records)} records, {created}")
    age = (today - created).days
    if age > MAX_AGE_DAYS:
        sys.exit(f"database is {age} days old")


def fetch(user: str, password: str) -> bytes:
    session = Session()
    login(session, user, password)
    _, data = session.request(download_link(session))
    check_database(data, datetime.now(timezone.utc).date())
    return data


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: fetch_neoline.py OUTPUT")
    user = os.environ.get("NEOLINE_LOGIN")
    password = os.environ.get("NEOLINE_PASS")
    if not user or not password:
        sys.exit("set NEOLINE_LOGIN and NEOLINE_PASS")
    # Only the error type is reported: messages and tracebacks may carry URLs.
    try:
        data = fetch(user, password)
    except urllib.error.HTTPError as error:
        sys.exit(f"request failed: HTTP {error.code}")
    except (OSError, http.client.HTTPException, ValueError) as error:
        sys.exit(f"request failed: {type(error).__name__}")
    Path(sys.argv[1]).write_bytes(data)


if __name__ == "__main__":
    main()
