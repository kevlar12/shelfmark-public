"""The admin login: browsing is open, changes need the password."""

import json
import re
import stat

import pytest
from typer.testing import CliRunner

from shelfmark.cli import app as cli
from shelfmark.config import get_paths
from shelfmark.core import catalogue, db, login, portable
from shelfmark.core.catalogue import BookInput, save_book
from shelfmark.web import OPEN_PAGES, create_app

PASSWORD = "correção de provas"


@pytest.fixture
def paths(tmp_path):
    paths = get_paths(tmp_path)
    paths.ensure_folders()
    with db.connect(paths.db) as conn:
        db.migrate(conn)
        save_book(conn, paths, BookInput(title="Persuasion", authors=["Jane Austen"], story_series="Novels",
                                         story_number="1"))
    return paths


@pytest.fixture
def app(paths):
    return create_app(paths.data_dir, lookup_client=object(), wiki_client=object())


@pytest.fixture
def locked(app, paths):
    login.set_password(paths, PASSWORD)
    return app


def sign_in(client, password=PASSWORD, **data):
    return client.post("/login", data={"password": password, **data})


def titles(paths):
    with db.connect(paths.db) as conn:
        return [r[0] for r in conn.execute("SELECT title FROM edition e JOIN copy c USING (edition_id)")]


# ---------------------------------------------------------------- without a password

def test_no_password_means_no_login(app, paths):
    client = app.test_client()
    page = client.get("/").get_data(as_text=True)
    assert "+ Add" in page and "Sign in" not in page and "Sign out" not in page
    assert client.get("/login").headers["Location"] == "/"
    client.post("/book/B000001/delete")
    assert titles(paths) == []


# ---------------------------------------------------------------- browsing and changing

def test_visitors_can_browse_and_export(locked):
    client = locked.test_client()
    for url in ("/", "/?q=persuasion", "/book/B000001", "/series", "/authors", "/people/1", "/sets", "/export"):
        assert client.get(url).status_code == 200, url
    assert client.get("/people/find?name=Jane+Austen").status_code == 302
    assert "Persuasion" in client.get("/export/download").get_data(as_text=True)
    assert client.get("/no-such-page").status_code == 404


def test_every_other_page_needs_the_login(locked, paths):
    """Goes through all the addresses there are, so a new page can't be forgotten."""
    client, checked = locked.test_client(), 0
    for rule in locked.url_map.iter_rules():
        if rule.endpoint in ("sign_in", "sign_out"):
            continue
        url = rule.build({a: 1 if type(rule._converters[a]).__name__ == "IntegerConverter" else "B000001"
                          for a in rule.arguments})[1]
        if "POST" in rule.methods:
            answer = client.post(url, data={"code": "B000001"})
            assert answer.status_code == 401 and "Nothing was saved" in answer.get_data(as_text=True), url
            checked += 1
        if "GET" in rule.methods and rule.endpoint not in OPEN_PAGES:
            answer = client.get(url)
            assert answer.status_code == 302 and answer.headers["Location"].startswith("/login?next="), url
            checked += 1
    assert checked > 35
    assert titles(paths) == ["Persuasion"]


def test_open_pages_exist_and_only_read(locked):
    rules = {r.endpoint: r for r in locked.url_map.iter_rules()}
    assert OPEN_PAGES <= rules.keys()
    assert not [name for name in OPEN_PAGES if "POST" in rules[name].methods]


def test_visitors_see_no_edit_buttons(locked, paths):
    with db.connect(paths.db) as conn:
        code = catalogue.save_set(conn, paths, catalogue.SetInput(title="Austen box"))
        catalogue.attach_to_set(conn, code, ["B000001"])
    client = locked.test_client()
    urls = ("/", "/book/B000001", "/series", "/authors", "/people/1", "/sets", f"/set/{code}")
    adapter = locked.url_map.bind("localhost")
    for url in urls:
        page = client.get(url).get_data(as_text=True)
        assert ">Sign in</a>" in page and 'method="post"' not in page, url
        for link in re.findall(r'(?:href|formaction)="(/[^"]*)"', page):
            endpoint, _ = adapter.match(link.split("?")[0])
            assert endpoint in OPEN_PAGES | {"sign_in"}, (url, link)
    sign_in(client)
    for url in urls:
        page = client.get(url).get_data(as_text=True)
        assert "+ Add" in page and "Sign out" in page and "Sign in</a>" not in page, url
    assert ">Delete</button>" in client.get("/book/B000001").get_data(as_text=True)


# ---------------------------------------------------------------- signing in and out

def test_signing_in_goes_back_and_allows_changes(locked, paths):
    client = locked.test_client()
    asked = client.get("/book/B000001/edit")
    assert "Admin sign in" in client.get(asked.headers["Location"]).get_data(as_text=True)
    done = sign_in(client, next="/book/B000001/edit")
    assert done.headers["Location"] == "/book/B000001/edit"
    cookie = done.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and PASSWORD not in cookie
    assert client.get("/book/B000001/edit").status_code == 200
    client.post("/logout")
    assert client.post("/book/B000001/delete").status_code == 401
    assert titles(paths) == ["Persuasion"]


def test_wrong_password(locked):
    client = locked.test_client()
    answer = sign_in(client, "guess")
    assert answer.status_code == 401 and "isn&#39;t right" in answer.get_data(as_text=True)
    assert client.get("/add").status_code == 302


def test_accents_typed_another_way(locked):
    assert sign_in(locked.test_client(), "correc\u0327a\u0303o de provas").status_code == 302


@pytest.mark.parametrize("target", ["https://example.com/", "//example.com", "/\\example.com", "/\t/example.com",
                                    "\\\\example.com", "javascript:alert(1)", ""])
def test_signing_in_never_leads_to_another_website(locked, target):
    assert sign_in(locked.test_client(), next=target).headers["Location"] == "/"


def test_made_up_and_old_cookies_are_refused(locked, paths, monkeypatch):
    client = locked.test_client()
    client.set_cookie("shelfmark_login", "admin")
    assert client.get("/add").status_code == 302
    token = login.new_token(login.load(paths))
    assert login.token_age(login.load(paths), token) < 5
    monkeypatch.setattr(login, "MAX_AGE", -1)
    assert login.token_age(login.load(paths), token) is None


def test_a_device_in_use_stays_signed_in(locked, monkeypatch):
    client = locked.test_client()
    sign_in(client)
    assert "Set-Cookie" not in client.get("/").headers                    # not on every page
    monkeypatch.setattr(login, "RENEW_AFTER", -1)
    assert "shelfmark_login=" in client.get("/").headers["Set-Cookie"]
    client.post("/logout")
    assert "Set-Cookie" not in client.get("/").headers                    # signing out isn't undone


def test_a_new_password_signs_everyone_out(locked, paths):
    client = locked.test_client()
    sign_in(client)
    login.set_password(paths, "another password")
    assert client.get("/add").status_code == 302                          # at once, no restart
    assert sign_in(client).status_code == 401
    assert sign_in(client, "another password").status_code == 302


def test_guessing_is_slowed_down(locked):
    client = locked.test_client()
    for _ in range(4):
        assert sign_in(client, "guess").status_code == 401
    assert sign_in(client, "guess").status_code == 429
    answer = sign_in(client)                                              # the right one has to wait too
    assert answer.status_code == 429 and "Wait " in answer.get_data(as_text=True)
    other = client.post("/login", data={"password": PASSWORD}, environ_base={"REMOTE_ADDR": "192.0.2.9"})
    assert other.status_code == 302                                       # someone else is not held up


def test_waits_grow_and_end():
    now = [1000.0]
    attempts = login.Attempts(clock=lambda: now[0])
    no, yes = (lambda: False), (lambda: True)
    waits = [attempts.check("a", no)[1] for _ in range(5)]
    assert waits == [0, 0, 0, 0, 30]
    now[0] += 31
    assert attempts.check("a", no) == (False, 60)
    now[0] += 61
    assert attempts.check("a", yes) == (True, 0)
    assert attempts.check("a", no) == (False, 0)                          # starts again from nothing
    for _ in range(30):
        now[0] += 901
        last = attempts.check("a", no)
    assert last == (False, 900)


# ---------------------------------------------------------------- the file

def test_the_file_is_private_and_has_no_password(paths):
    login.set_password(paths, PASSWORD)
    file = paths.data_dir / "login.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert PASSWORD not in json.dumps(json.loads(file.read_text()), ensure_ascii=False)


@pytest.mark.parametrize("content", ["", "{", "[]", "{}", '{"password": "", "key": ""}', '{"password": "x"}'])
def test_a_damaged_file_never_opens_the_door(locked, paths, content):
    (paths.data_dir / "login.json").write_text(content)
    client = locked.test_client()
    assert client.get("/").status_code == 200
    assert client.post("/book/B000001/delete").status_code == 401
    assert "set-password" in client.get("/login").get_data(as_text=True)
    assert sign_in(client).status_code == 200 and client.get("/add").status_code == 302
    login.set_password(paths, PASSWORD)
    assert sign_in(client).status_code == 302


def test_portable_mode_has_its_own_code_instead(paths):
    login.set_password(paths, PASSWORD)
    info = portable.Portable(access_code="x" * 32, port=8095, lan_address="192.168.1.23", hostname="laptop",
                             settings_file=paths.data_dir / "portable.json")
    client = create_app(paths.data_dir, lookup_client=object(), portable=info).test_client()
    assert client.get("/add").status_code == 200
    page = client.get("/", base_url="http://192.168.1.23:8095", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert page.status_code == 403 and "Sign in" not in page.get_data(as_text=True)


# ---------------------------------------------------------------- the commands

def test_commands(paths):
    run = lambda *args, **kw: CliRunner().invoke(cli, [*args, "--data-dir", str(paths.data_dir)], **kw)
    done = run("set-password", input="short\nshort\nlong enough\nlong enough\n")
    assert done.exit_code == 0 and "at least 8" in done.output and "long enough" not in done.output
    assert login.password_ok(login.load(paths), "long enough")
    assert run("remove-password", input="n\n").exit_code == 1 and login.load(paths)
    assert run("remove-password", "--yes").exit_code == 0 and login.load(paths) is None
