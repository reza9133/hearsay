"""Shared harness for the direct-mode suite.

The web and the model are replaced by two small objects a test can program; value transfers are
captured from the real EmitExternalMessage the contract sends, so the payout path under test is
the shipped one.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = os.environ.get("CONTRACT_PATH", str(ROOT / "contracts" / "hearsay.py"))
RUNNER = os.environ.get("GENVM_VERSION", "v0.6.0-rc16")

GEN = 10**18
BOND = GEN // 100  # 0.01 GEN
STAKE = BOND * 2_000 // 10_000
REWARD = BOND * 6_000 // 10_000
NOTICE = 600
T0 = int(datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc).timestamp())

STUDY_URL = "https://journal.example.com/study"
PRESS_URL = "https://uni.example.com/news/release"
NEWS_URL = "https://daily.example.com/health/story"

STUDY_SENTENCE = "In a trial with 40 mice, compound QZ-7 may reduce the time to fall asleep by about 12 percent."
STUDY = f"""<html><head><title>Study</title><style>p {{ color: red }}</style></head><body>
<h1>Compound QZ-7 and sleep latency</h1>
<p>{STUDY_SENTENCE}</p>
<p>The compound has not been tested in humans.</p>
</body></html>"""
PRESS = f"""<html><body><h1>University press release</h1>
<p>Our laboratory reports that compound QZ-7 helped mice fall asleep faster.</p>
<p>Read the <a href="{STUDY_URL}">published study</a> for details.</p></body></html>"""
NEWS = f"""<html><body><h1>Daily health</h1>
<p>New compound QZ-7 cures insomnia, researchers show.</p>
<p>Source: <a href="{PRESS_URL}">university release</a>.</p></body></html>"""

CLAIM = "Compound QZ-7 cures insomnia in humans."
CHAIN = [NEWS_URL, PRESS_URL, STUDY_URL]


class Web:
    """url -> (status, body). `rendered` overrides what a headless browser would show."""

    def __init__(self):
        self.pages = {NEWS_URL: (200, NEWS), PRESS_URL: (200, PRESS), STUDY_URL: (200, STUDY)}
        self.rendered = {}
        self.fetches = []

    def set(self, url, body, status=200):
        self.pages[url] = (status, body)

    def drop(self, url):
        self.pages.pop(url, None)


class Model:
    """Programmable answers for the five prompts. A value may be a dict, a raw string or a
    function of the prompt."""

    def __init__(self):
        self.admission = {"checkable": True, "reason": "It can be checked."}
        self.hearing = {"finding": "DENIED", "quote": "", "reason": "The source agrees."}
        self.revision = {"finding": "DENIED", "quote": "", "reason": "As strong as before."}
        self.restate = {"restatement": "QZ-7 has not been tested in humans."}
        self.review = {"faithful": True}
        self.prompts = []

    def answer(self, prompt):
        self.prompts.append(prompt)
        for marker, value in (
            ("HEARSAY ADMISSION", self.admission),
            ("HEARSAY HEARING", self.hearing),
            ("HEARSAY REVISION", self.revision),
            ("HEARSAY RESTATEMENT", self.restate),
            ("HEARSAY REVIEW", self.review),
        ):
            if prompt.startswith(marker):
                if callable(value):
                    value = value(prompt)
                return value if isinstance(value, str) else json.dumps(value)
        raise AssertionError("unexpected prompt: " + prompt[:60])

    def count(self, marker):
        return sum(p.startswith(marker) for p in self.prompts)

    def upheld(self, quote):
        self.hearing = {"finding": "UPHELD", "quote": quote, "reason": "The source says less."}

    def revised(self, quote):
        self.revision = {"finding": "UPHELD", "quote": quote, "reason": "The page took it back."}


@pytest.fixture
def web(monkeypatch):
    from gltest.direct import wasi_mock

    w = Web()

    def request(vm, data):
        url = data.get("url", "")
        w.fetches.append(url)
        if url not in w.pages:
            return {"error": "unreachable"}
        status, body = w.pages[url]
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        return {"ok": {"response": {"status": status, "headers": {}, "body": raw}}}

    def render(vm, data):
        url = data.get("url", "")
        if url not in w.rendered:
            return {"error": "cannot render"}
        return {"ok": {"text": w.rendered[url]}}

    monkeypatch.setattr(wasi_mock, "_handle_web_request", request)
    monkeypatch.setattr(wasi_mock, "_handle_web_render", render)
    return w


@pytest.fixture
def model(monkeypatch):
    """genlayer-test 0.30.0 pre-parses JSON mocks into dicts, but GenVM v0.4 hands the SDK a
    JSON string; answering with text keeps the contract's real decode path under test."""
    from gltest.direct import wasi_mock

    m = Model()
    monkeypatch.setattr(
        wasi_mock, "_handle_llm_request", lambda vm, data: {"ok": m.answer(data.get("prompt", ""))}
    )
    return m


def hx(a) -> str:
    if isinstance(a, str):
        return a.lower()
    if hasattr(a, "as_hex"):
        return str(a.as_hex).lower()
    return "0x" + bytes(a).hex()


class App:
    """The deployed contract plus the helpers every test needs."""

    def __init__(self, vm, contract, web, model, accounts):
        self.vm, self.c, self.web, self.model = vm, contract, web, model
        self.author, self.skeptic, self.other, self.fourth = accounts[:4]
        self.sent = []  # (recipient, amount) of every transfer emitted
        self.clock = 0

        def hook(_vm, request):
            message = request.get("EmitExternalMessage")
            if message is not None:
                self.sent.append((hx(message["address"]), int(message["value"])))
                return {"ok": None}
            return None

        vm._gl_call_hook = hook

    @property
    def module(self):
        return sys.modules[f"_contract_{Path(CONTRACT).stem}"]

    def at(self, offset):
        self.clock = offset
        stamp = datetime.fromtimestamp(T0 + offset, tz=timezone.utc)
        self.vm.warp(stamp.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def later(self, seconds):
        self.at(self.clock + seconds)

    def by(self, who, value=0):
        self.vm.sender = who
        self.vm.value = value
        return self.c

    def fund(self, who, amount=10 * BOND):
        self.vm.deal(who, 1000 * GEN)
        self.by(who, amount).deposit()
        self.vm.value = 0

    def publish(self, claim=CLAIM, sources=None, bond=BOND, notice=NOTICE, who=None):
        return self.by(who or self.author).publish(claim, list(sources or CHAIN), bond, notice)

    def live(self, **kw):
        cid = self.publish(**kw)
        assert self.by(kw.get("who") or self.author).admit(cid) == "LIVE", self.claim(cid)["note"]
        return cid

    def challenge(self, cid, node, charge, who=None):
        return self.by(who or self.skeptic).challenge(cid, node, charge)

    def hear(self, hid, who=None):
        return self.by(who or self.other).hear(hid)

    def claim(self, cid):
        return json.loads(self.c.get_claim(cid))

    def hearing(self, hid):
        return json.loads(self.c.get_hearing(hid))

    def stats(self):
        return json.loads(self.c.stats())

    def credit(self, who):
        return int(self.c.credit_of(hx(who)))

    def record(self, who):
        return json.loads(self.c.record_of(hx(who)))

    def books(self):
        """Independent check of the ledger against the claims and hearings."""
        s = self.stats()
        claims = [self.claim(i) for i in range(s["claims"])]
        hearings = [self.hearing(i) for i in range(s["hearings"])]
        locked = sum(int(c["bond"]) for c in claims if c["state"] in ("DRAFT", "LIVE", "RETIRING"))
        locked += sum(int(h["stake"]) for h in hearings if h["status"] == "OPEN")
        assert int(s["locked"]) == locked
        assert s["balanced"] is True
        burned = sum(int(c["bond"]) - int(c["bond"]) * 6_000 // 10_000 for c in claims if c["state"] == "BROKEN")
        assert int(s["burned"]) == burned
        assert int(s["withdrawn"]) == sum(v for _a, v in self.sent)
        for c in claims:
            open_now = sum(1 for h in hearings if h["claim_id"] == c["id"] and h["status"] == "OPEN")
            assert c["open_hearings"] == open_now
        return s


@pytest.fixture
def app(direct_vm, direct_deploy, direct_accounts, web, model):
    direct_vm.check_pickling = True
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    a = App(direct_vm, contract, web, model, direct_accounts)
    a.at(0)
    for who in (a.author, a.skeptic, a.other):
        a.fund(who)
    return a
