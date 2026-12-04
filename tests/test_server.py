"""The web server: who may connect, the token rule, and the main endpoints."""

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from assistant.server import net
from assistant.server.app import create_app

from .fakes import call
from .helpers import FakeLaptop, make_core

LAPTOP = "127.0.0.1"
PHONE = "192.168.1.23"


@pytest.fixture
def core(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("open_app", app="chrome"), reply="Chrome is open.")
    return core


def browser(core, host=LAPTOP, token=None, address="localhost:8765", app=None):
    """A test browser at the given network address."""
    client = TestClient(app or create_app(core), base_url=f"http://{address}",
                        client=(host, 50000))
    if token != "":
        token = token or core.security.devices.laptop_token()
        client.headers["Authorization"] = f"Bearer {token}"
    return client


def pair_phone(core, app=None):
    """Pair a phone from the laptop and return a browser on the phone."""
    app = app or create_app(core)
    reply = browser(core, app=app).post("/api/security/devices", json={"name": "My phone"})
    assert reply.status_code == 200
    token = reply.json()["links"][0].split("#token=")[1]
    return browser(core, PHONE, token, app=app), reply.json()


# --- who may connect ---------------------------------------------------------------

def test_every_api_request_needs_a_token(core):
    assert browser(core, token="").get("/api/state").status_code == 401
    assert browser(core, token="wrong").get("/api/state").status_code == 401
    assert browser(core).get("/api/state").status_code == 200


def test_the_internet_is_refused_even_with_the_right_token(core):
    for host in ("8.8.8.8", "203.0.113.9", "not-an-address"):
        assert browser(core, host).get("/api/state").status_code == 403


def test_home_network_and_tailscale_are_accepted(core):
    phone, _ = pair_phone(core)
    assert phone.get("/api/state").status_code == 200
    app = create_app(core)
    _, pairing = pair_phone(core, app)
    token = pairing["links"][0].split("#token=")[1]
    assert browser(core, "100.101.102.103", token, app=app).get("/api/state").status_code == 200


def test_requests_addressed_to_a_strange_name_are_refused(core):
    # A web page on the internet that points its name at 127.0.0.1 (DNS rebinding).
    assert browser(core, address="evil.example.com").get("/api/state").status_code == 403
    assert browser(core, address="my-laptop.tail1234.ts.net").get("/api/state").status_code == 200


def test_repeated_wrong_tokens_are_slowed_down(core):
    client = browser(core, PHONE, token="guess")
    codes = [client.get("/api/state").status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[-1] == 429


def test_only_the_laptop_can_fetch_its_own_token(core):
    assert browser(core, token="").get("/api/local-token").json()["token"]
    assert browser(core, PHONE, token="").get("/api/local-token").status_code == 403
    # A proxy on the laptop (for example "tailscale serve") is not the laptop's browser.
    proxied = browser(core, token="")
    reply = proxied.get("/api/local-token", headers={"X-Forwarded-For": "100.64.0.9"})
    assert reply.status_code == 403


def test_address_rules():
    assert net.client_allowed("127.0.0.1") and net.client_allowed("192.168.0.5")
    assert net.client_allowed("10.1.2.3") and net.client_allowed("100.64.0.1")
    assert net.client_allowed("::1")
    assert not net.client_allowed("1.1.1.1") and not net.client_allowed("")
    assert net.host_header_allowed("localhost:8765") and net.host_header_allowed("192.168.1.5:8766")
    assert net.host_header_allowed("[::1]:8765")
    assert not net.host_header_allowed("attacker.com")


def test_certificate_is_made_once(tmp_path):
    cert, key = net.ensure_certificate(tmp_path)
    assert b"BEGIN CERTIFICATE" in cert.read_bytes()
    assert net.ensure_certificate(tmp_path) == (cert, key)


# --- the app and its state ------------------------------------------------------------

def test_the_app_page_loads_without_a_token(core):
    page = browser(core, token="").get("/")
    assert page.status_code == 200 and 'id="room"' in page.text
    assert browser(core, token="").get("/manifest.webmanifest").status_code == 200


def test_state_tells_laptop_and_phone_apart(core):
    state = browser(core).get("/api/state").json()
    assert state["device"] == {"id": "laptop", "name": "Laptop", "local": True}
    assert state["name"] == "Assistant" and state["wake_phrase"] == "hey assistant"
    phone, _ = pair_phone(core)
    assert phone.get("/api/state").json()["device"]["local"] is False


def test_system_panel_values(core):
    system = browser(core).get("/api/system").json()
    assert {"time", "cpu", "memory", "battery", "online", "mode"} <= set(system)


# --- commands ---------------------------------------------------------------------------

def test_a_typed_command_runs_an_action(core):
    reply = browser(core).post("/api/command", json={"text": "open chrome"}).json()
    assert reply["text"] == "Opened Google Chrome."
    assert reply["actions"] == [{"action": "open_app", "status": "done",
                                 "message": "Opened Google Chrome."}]
    assert reply["provider"] == "claude"


def test_live_events_reach_the_app(core):
    app = create_app(core)
    client = browser(core, app=app)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        socket.send_json({"token": core.security.devices.laptop_token()})
        assert socket.receive_json()["type"] == "hello"
        client.post("/api/command", json={"text": "open chrome"})
        kinds = []
        while "reply" not in kinds:
            kinds.append(socket.receive_json()["type"])
    assert kinds.index("heard") < kinds.index("action") < kinds.index("reply")
    assert "reply_part" in kinds and "state" in kinds


def test_live_connection_needs_the_token(core):
    client = browser(core)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        socket.send_json({"token": "wrong"})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


def test_live_connection_from_another_site_is_refused(core):
    client = browser(core)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("ws://localhost:8765/ws", headers={"Origin": "https://evil.example.com"}):
            pass


def test_confirm_button(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("close_app", app="chrome"))
    client = browser(core)
    reply = client.post("/api/command", json={"text": "close chrome"}).json()
    assert reply["pending"]["action"] == "close_app" and laptop.did("quit_app") == []
    assert client.get("/api/state").json()["pending"]["what"] == "close the app Google Chrome"
    client.post("/api/confirm", json={"yes": True})
    assert laptop.did("quit_app") == [("quit_app", "Google Chrome")]


def test_activity_lists_turns_and_actions(core):
    client = browser(core)
    client.post("/api/command", json={"text": "open chrome"})
    activity = client.get("/api/activity").json()
    assert [t["role"] for t in activity["turns"]] == ["user", "assistant"]
    assert activity["actions"][0]["action"] == "open_app"
    assert activity["devices"]["laptop"] == "Laptop"


# --- settings ------------------------------------------------------------------------------

def test_settings_can_be_read_and_changed(core):
    client = browser(core)
    data = client.get("/api/settings").json()
    assert data["settings"]["ai_mode"] == "auto" and "hf_alpha" in data["choices"]["voice_hi"]
    result = client.put("/api/settings", json={"assistant_name": "Orion", "ai_mode": "free"})
    assert result.status_code == 200
    assert core.settings.name == "Orion" and core.settings.effective_mode == "free"
    assert client.get("/api/state").json()["wake_phrase"] == "hey orion"


def test_bad_settings_change_nothing(core):
    client = browser(core)
    result = client.put("/api/settings", json={"ai_mode": "free", "voice_speed": 99})
    assert result.status_code == 400
    assert core.settings.get("ai_mode") == "auto"


def test_a_phone_can_only_change_safe_settings(core):
    phone, _ = pair_phone(core)
    assert phone.put("/api/settings", json={"ai_mode": "free"}).status_code == 200
    for key, value in [("assistant_name", "Mallory"), ("voice_lock", False),
                       ("disabled_actions", []), ("phone_access", True)]:
        assert phone.put("/api/settings", json={key: value}).status_code == 403


def test_action_list_for_the_settings_screen(core):
    actions = browser(core).get("/api/actions").json()
    by_name = {a["name"]: a for a in actions}
    assert by_name["close_app"]["asks"] == "always"
    assert by_name["lock_screen"]["asks"] == "with free models"
    assert by_name["open_app"]["asks"] == "never" and by_name["open_app"]["enabled"]


# --- security -----------------------------------------------------------------------------------

def test_pin_can_be_set_on_the_laptop_and_used_to_unlock(core):
    client = browser(core)
    assert client.post("/api/security/pin", json={"pin": "12"}).status_code == 400
    assert client.post("/api/security/pin", json={"pin": "4821"}).status_code == 200
    assert client.get("/api/state").json()["security"]["pin_set"] is True
    assert client.post("/api/security/unlock", json={"pin": "0000"}).json()["ok"] is False
    assert client.post("/api/security/unlock", json={"pin": "4821"}).json()["ok"] is True
    assert client.get("/api/state").json()["security"]["unlocked"] is True
    # Changing the PIN needs the current one.
    assert client.post("/api/security/pin", json={"pin": "9999"}).status_code == 403
    assert client.post("/api/security/pin",
                       json={"pin": "9999", "current": "4821"}).status_code == 200


def test_too_many_wrong_pins_lock_the_pin(core):
    client = browser(core)
    client.post("/api/security/pin", json={"pin": "4821"})
    for _ in range(5):
        client.post("/api/security/unlock", json={"pin": "1111"})
    reply = client.post("/api/security/unlock", json={"pin": "4821"}).json()
    assert reply["ok"] is False and "Too many" in reply["message"]


def test_a_phone_cannot_change_security(core):
    phone, _ = pair_phone(core)
    assert phone.post("/api/security/pin", json={"pin": "1234"}).status_code == 403
    assert phone.post("/api/security/devices", json={"name": "Second"}).status_code == 403
    assert phone.post("/api/security/voice/sample").status_code == 403
    assert phone.post("/api/security/face/sample").status_code == 403
    assert phone.delete("/api/security/voice").status_code == 403
    assert phone.post("/api/talk").status_code == 403


def test_pairing_gives_a_link_and_a_code_and_can_be_undone(core):
    app = create_app(core)
    phone, pairing = pair_phone(core, app)
    assert pairing["links"][0].startswith("https://") and "<svg" in pairing["qr"]
    # The QR picture can be scaled to any size: it has a viewBox and no fixed size.
    svg = pairing["qr"].split(">", 1)[0]
    assert "viewBox" in svg and "width=" not in svg and "height=" not in svg
    # The white frame cameras need (4 squares on each side) is part of the picture.
    side = int(svg.split('viewBox="0 0 ')[1].split()[0])
    assert f'fill="#fff" d="M0 0h{side}v{side}h-{side}z"' in pairing["qr"]
    # The same token is given as a code that can be pasted on the phone.
    assert pairing["links"][0].endswith("#token=" + pairing["code"])
    assert phone.headers["Authorization"] == f"Bearer {pairing['code']}"
    assert phone.get("/api/state").json()["device"]["name"] == "My phone"
    listed = browser(core, app=app).get("/api/security/devices").json()
    assert [d["name"] for d in listed["devices"]] == ["My phone"]
    browser(core, app=app).delete(f"/api/security/devices/{pairing['id']}")
    assert phone.get("/api/state").status_code == 401


def test_sensitive_action_from_a_phone_needs_the_pin(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("forget_fact", about="college"))
    core.security.set_pin("4821")
    core.memory.add_fact("my college is IIT Kanpur")
    app = create_app(core)
    phone, _ = pair_phone(core, app)
    phone.post("/api/command", json={"text": "forget my college"})
    blocked = phone.post("/api/confirm", json={"yes": True}).json()
    assert blocked["actions"][0]["status"] == "blocked" and len(core.memory.facts()) == 1

    assert phone.post("/api/security/unlock", json={"pin": "4821"}).json()["ok"]
    phone.post("/api/command", json={"text": "forget my college"})
    done = phone.post("/api/confirm", json={"yes": True}).json()
    assert done["actions"][0]["status"] == "done" and core.memory.facts() == []


def test_pairing_link_can_use_a_fixed_address(core, monkeypatch):
    monkeypatch.setenv("ASSISTANT_PHONE_URL", "https://my-laptop.tail1234.ts.net/")
    reply = browser(core).post("/api/security/devices", json={"name": "Phone"}).json()
    assert reply["links"][0].startswith("https://my-laptop.tail1234.ts.net/#token=")


def test_a_phone_through_a_tailscale_proxy_is_not_the_laptop(core):
    # "tailscale serve" forwards requests from 127.0.0.1 and adds a header.
    app = create_app(core)
    _, pairing = pair_phone(core, app)
    token = pairing["links"][0].split("#token=")[1]
    proxied = browser(core, LAPTOP, token, address="my-laptop.tail1234.ts.net", app=app)
    proxied.headers["X-Forwarded-For"] = "100.90.80.70"
    assert proxied.get("/api/state").json()["device"]["local"] is False
    assert proxied.post("/api/security/pin", json={"pin": "1234"}).status_code == 403
    # Even the laptop's own token does not make a proxied request "local".
    laptop_token = browser(core, address="my-laptop.tail1234.ts.net", app=app)
    laptop_token.headers["X-Forwarded-For"] = "100.90.80.70"
    assert laptop_token.get("/api/state").json()["device"]["local"] is False


def test_add_phone_dialog_is_in_the_page(core):
    """The dialog scrolls, the QR code is a scalable square, and there are copy buttons."""
    client = browser(core, token="")
    page = client.get("/").text
    assert '<dialog class="dialog" id="pair-dialog"' in page
    assert 'id="pair-qr"' in page and 'data-copy="pair-code"' in page
    assert 'id="gate-code"' in page                      # a phone can paste the code instead
    css = client.get("/app.css").text
    dialog = css.split(".dialog {")[1].split("}")[0]
    assert "max-height: calc(100dvh - 24px)" in dialog and "overflow-y: auto" in dialog
    qr = css.split(".qr {")[1].split("}")[0]
    assert "width: min(280px, 100%)" in qr and "aspect-ratio: 1" in qr
    assert "background: #ffffff" in qr and "padding: 10px" in qr


def test_the_web_app_scripts_have_no_syntax_errors():
    """A broken script would leave the page stuck on "Starting"."""
    import shutil
    import subprocess

    from assistant.server.app import WEB_DIR

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    for script in sorted(WEB_DIR.glob("*.js")):
        done = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
        assert done.returncode == 0, f"{script.name}: {done.stderr[:300]}"


def test_every_element_the_script_looks_up_is_in_the_page():
    """The script finds page elements by id. A missing one stops the script when it is used."""
    import re

    from assistant.server.app import WEB_DIR

    page = (WEB_DIR / "index.html").read_text()
    script = (WEB_DIR / "app.js").read_text()
    in_page = set(re.findall(r'id="([\w-]+)"', page))
    wanted = set(re.findall(r'\$\("([\w-]+)"\)', script))
    made_by_script = {"pair-link-0"}
    assert wanted - in_page - made_by_script == set()
    # Every on/off setting in the script's list has its switch in the page.
    switches = re.search(r"const SWITCHES = \[(.*?)\];", script, re.S).group(1)
    for key in re.findall(r'"(\w+)"', switches):
        assert f"set-{key}" in in_page, key
    # Every slider and "segmented" switch in the page belongs to a real setting.
    from assistant.settings import DEFAULTS

    for key in re.findall(r'id="set-(\w+)"', page) + re.findall(r'data-setting="(\w+)"', page):
        assert key in DEFAULTS, key


def test_actions_are_filed_under_the_command_that_caused_them(data_dir, monkeypatch, tmp_path):
    """On the Activity screen, an exchange shows the actions between its command and the next."""
    import time

    FakeLaptop(monkeypatch, tmp_path)

    def decide(text):
        return call("set_timer", minutes=1) if "timer" in text else call("open_app", app="chrome")

    core, _ = make_core(data_dir, decide=decide)
    core.brain.handle("open chrome")
    time.sleep(0.02)
    core.brain.handle("set a timer")
    data = browser(core).get("/api/activity").json()
    said = [t for t in data["turns"] if t["role"] == "user"]
    for turn, expected in zip(said, ["open_app", "set_timer"]):
        later = [t["ts"] for t in said if t["ts"] > turn["ts"]]
        end = min(later) if later else float("inf")
        mine = [a["action"] for a in data["actions"] if turn["ts"] <= a["ts"] < end]
        assert mine == [expected], (turn["text"], mine)
