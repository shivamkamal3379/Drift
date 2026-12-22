"""Unit tests for the parts that need no screen, keyboard or model."""
import pytest

from drift import instant
from drift.agent import describe, parse_reply
from drift.providers.base import split_content
from drift.providers.openai_compat import KEEP_IMAGES, OpenAICompatSession
from drift.screen import Shot, resized_size
from drift.winput import parse_combo


def test_resized_size_fits_limits():
    assert resized_size(1000, 600) == (1000, 600)
    w, h = resized_size(1920, 1080)
    assert w <= 1568 and h <= 1568
    assert -(-w // 28) * -(-h // 28) <= 1568
    assert abs(w / h - 1920 / 1080) < 0.01


def test_shot_maps_back_to_screen():
    s = Shot(left=100, top=0, width=1920, height=1080, img_w=960, img_h=540, jpeg_b64="")
    assert s.to_screen(0, 0) == (100, 0)
    assert s.to_screen(480, 270) == (100 + 960, 540)
    assert s.to_screen(5000, -3) == (100 + 1918, 0)  # clamped
    assert s.to_image(100 + 960, 540) == (480, 270)


def test_parse_combo():
    assert parse_combo("ctrl+shift+t") == [0xA2, 0xA0, ord("T")]
    assert parse_combo("Enter") == [0x0D]
    assert parse_combo("win+r") == [0x5B, ord("R")]
    assert parse_combo("f5") == [0x74]
    with pytest.raises(ValueError):
        parse_combo("ctrl+nosuchkey")


@pytest.mark.parametrize("text,expected", [
    ("scroll down", {"do": "scroll", "amount": -5}),
    ("scroll up a lot", {"do": "scroll", "amount": 15}),
    ("new tab", {"do": "key", "keys": "ctrl+t"}),
    ("press ctrl+shift+t", {"do": "key", "keys": "ctrl+shift+t"}),
    ("open notepad", {"do": "open", "target": "notepad"}),
    ("open github.com", {"do": "open", "target": "https://github.com"}),
])
def test_instant_commands(text, expected):
    acts = instant.parse(text)
    assert acts and all(acts[0].get(k) == v for k, v in expected.items())


@pytest.mark.parametrize("text", [
    "open the latest email from Sam", "find cheap flights to Delhi", "what is on my screen",
])
def test_instant_leaves_real_requests_to_the_model(text):
    assert instant.parse(text) is None


def test_close_window_is_risky():
    assert instant.parse("close window")[0]["risky"] is True


def test_parse_reply_variants():
    plan = {"say": "hi", "actions": [], "done": True, "answer": "ok"}
    assert parse_reply('{"say": "hi", "actions": [], "done": true, "answer": "ok"}') == plan
    assert parse_reply('```json\n{"say": "hi", "actions": [], "done": true, "answer": "ok"}\n```') == plan
    assert parse_reply('Sure! {"say": "hi", "actions": [], "done": true, "answer": "ok"} hope it helps') == plan
    assert parse_reply("no json here") is None


def test_describe():
    assert describe({"do": "click", "label": "Send"}) == "click Send"
    assert describe({"do": "click", "label": "file", "clicks": 2}) == "double-click file"
    assert describe({"do": "type", "text": "hello"}) == "type “hello”"
    assert describe({"do": "key", "keys": "ctrl+l"}) == "press ctrl+l"


def test_split_content():
    imgs, text = split_content([
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAA"}},
        {"type": "text", "text": "hello"},
    ])
    assert imgs == [("image/jpeg", "AAA")] and text == "hello"


def test_openai_compat_keeps_only_recent_screenshots():
    s = OpenAICompatSession("ollama", "http://localhost:1/v1", "m", "sys", None)
    for i in range(KEEP_IMAGES + 3):
        s.messages.append({"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,x"}},
            {"type": "text", "text": str(i)}]})
        s._trim_images()
    with_images = [m for m in s.messages if m["role"] == "user"
                   and any(p.get("type") == "image_url" for p in m["content"])]
    assert len(with_images) == KEEP_IMAGES


def test_envfile_parse_and_set(tmp_path, monkeypatch):
    from drift import envfile
    text = '# c\nA=1\nexport B="two words"\nC=3 # note\nbad line\nD=\n'
    assert envfile.parse(text) == {"A": "1", "B": "two words", "C": "3", "D": ""}
    f = tmp_path / ".env"
    f.write_text("X=old\n# keep me\n", encoding="utf-8")
    monkeypatch.delenv("X", raising=False)
    envfile.set_value("X", "new", f)
    envfile.set_value("Y", "y", f)
    body = f.read_text(encoding="utf-8")
    assert "X=new" in body and "Y=y" in body and "# keep me" in body and "X=old" not in body


def test_config_env_overrides(monkeypatch, tmp_path):
    from drift import config
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setenv("DRIFT_PROVIDER", "ollama")
    monkeypatch.setenv("DRIFT_MODEL", "qwen2.5vl")
    cfg = config.Config.load()
    assert cfg.provider == "ollama" and cfg.model == "qwen2.5vl"


def test_env_overrides_never_reach_the_config_file(monkeypatch, tmp_path):
    from drift import config
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setenv("DRIFT_PROVIDER", "ollama")
    cfg = config.Config.load()
    cfg.mode = "guide"
    cfg.save()
    monkeypatch.delenv("DRIFT_PROVIDER")
    again = config.Config.load()
    assert again.provider == "claude-cli" and again.mode == "guide"


@pytest.mark.parametrize("text,url", [
    ("search lofi on youtube", "https://www.youtube.com/results?search_query=lofi"),
    ("Open YouTube and search for cat videos.", "https://www.youtube.com/results?search_query=cat+videos"),
    ("search C++ on google", "https://www.google.com/search?q=C%2B%2B"),
])
def test_instant_searches(text, url):
    assert instant.parse(text)[0]["target"] == url


@pytest.mark.parametrize("text", ["open youtube and search lofi and play the first one", "open notepad and write hi",
                                  "search for the settings icon", "open the last file I edited", "mera resume kholo"])
def test_bigger_requests_go_to_the_model(text):
    assert instant.parse(text) is None


def test_app_lookup(monkeypatch):
    from drift import apps
    monkeypatch.setattr(apps, "_index", {})
    apps._set([{"Name": "Google Chrome", "AppID": "Chrome"}, {"Name": "Uninstall Foo", "AppID": "x"},
               {"Name": "Visual Studio Code", "AppID": "Code"}, {"Name": "Foo Player", "AppID": "foo"}])
    assert apps.resolve("Chrome") == ("app", "shell:AppsFolder\\Chrome")
    assert apps.resolve("vs code")[1].endswith("Code")
    assert apps.resolve("foo")[1].endswith("foo")
    assert apps.resolve("my downloads folder") == ("folder", "shell:Downloads")
    assert apps.resolve("youtube")[0] == "site"
    assert apps.resolve("some app I don't have") is None


@pytest.fixture
def server():
    """A local web server that answers with a scripted list of (status, json)."""
    import http.server
    import json
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            srv.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = srv.script.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.seen, srv.script = [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


OK = {"choices": [{"message": {"content": "hi"}}]}
ASK = [{"type": "text", "text": "hello"}]


def _session(server, provider="openai-compatible"):
    from drift.providers.openai_compat import OpenAICompatSession
    return OpenAICompatSession(provider, f"http://127.0.0.1:{server.server_port}", "m", "sys", None)


def test_brief_outages_are_retried(server):
    server.script = [(503, {}), (200, OK)]
    assert _session(server).ask(ASK) == "hi" and len(server.seen) == 2


def test_a_bad_key_is_not_retried(server):
    from drift.providers import BrainError
    server.script = [(401, {"error": "nope"})]
    with pytest.raises(BrainError, match="API key was rejected"):
        _session(server).ask(ASK)


def test_token_limit_parameter_adapts(server):
    server.script = [(400, {"error": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'"}), (200, OK)]
    assert _session(server).ask(ASK) == "hi"
    assert "max_tokens" in server.seen[0] and "max_completion_tokens" in server.seen[1]
