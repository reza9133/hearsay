"""The live script, rehearsed against the real contract: same Scenario class, direct-mode chain.

The point is to debug the script itself (and its second ledger) before it spends real time on
Studionet, including runs where the models disagree with what the script hopes for."""

import sys

import pytest

from conftest import GEN, ROOT, T0, hx

sys.path.insert(0, str(ROOT / "scripts"))
from chain import Tx, execution_outcome, find_address  # noqa: E402
from live_e2e import FIXTURES, PEOPLE, Report, Scenario  # noqa: E402

BASE = "https://pages.example.com/fixtures"
FEE = 10**14
UNTESTED = "The compound has not been tested in humans."


class Rehearsal:
    contract = "contract"

    def __init__(self, app, fail_once=()):
        self.app = app
        self.accounts = dict(zip(PEOPLE, (app.author, app.skeptic, app.fourth)))  # stranger: no credit
        held = sum(int(app.stats()[k]) for k in ("owed", "locked", "burned"))  # harness pre-funding
        self.native = {hx(a): 5 * GEN for a in self.accounts.values()} | {self.contract: held}
        self.fail_once = set(fail_once)  # calls that "reach no consensus" the first time

    def address(self, name):
        return hx(self.accounts[name])

    def balance(self, address):
        return self.native[address]

    def now(self):
        return T0 + self.app.clock

    def sleep_until(self, timestamp, reason):
        self.app.at(max(self.app.clock, timestamp - T0))

    def read(self, function, args):
        self.app.vm.value = 0
        return getattr(self.app.c, function)(*args)

    def write(self, name, function, args, value=0):
        tx = Tx(function)
        if function in self.fail_once:
            self.fail_once.discard(function)
            tx.status, tx.note = "UNDETERMINED", "validators disagreed"
            return tx
        who, sent = self.address(name), len(self.app.sent)
        try:
            getattr(self.app.by(self.accounts[name], value), function)(*args)
            tx.ok, tx.status = True, "FINALIZED"
        except Exception as error:
            assert "[EXPECTED]" in str(error) or "[LLM_ERROR]" in str(error), repr(error)
            tx.reverted, tx.status, tx.note = True, "FINALIZED", str(error)
        self.app.vm.value = 0
        if tx.ok:
            self.native[who] -= value + FEE
            self.native[self.contract] += value
            for to, amount in self.app.sent[sent:]:
                self.native[to] += amount
                self.native[self.contract] -= amount
        return tx


def serve_fixtures(app):
    assert {p.name for p in (ROOT / "fixtures" / "pages").glob("*.html")} == set(FIXTURES)
    for name in FIXTURES:
        app.web.set(f"{BASE}/{name}", (ROOT / "fixtures" / "pages" / name).read_text(encoding="utf-8"))


def expected_models(app):
    app.model.admission = lambda prompt: {"checkable": "delightful" not in prompt}

    def hearing(prompt):
        if "cures insomnia in humans.</claim>" in prompt and "ALLEGATION (SCOPE)" in prompt:
            return {"finding": "UPHELD", "quote": UNTESTED, "reason": "Mice, not humans."}
        return {"finding": "DENIED", "quote": "", "reason": "As the source says."}

    app.model.hearing = hearing


def run(app, **kw):
    serve_fixtures(app)
    chain = Rehearsal(app, **kw)
    report = Report(None)
    Scenario(chain, report, BASE).run()
    return report


def test_rehearsal_when_the_models_agree_with_the_script(app):
    expected_models(app)
    report = run(app)
    log = "\n".join(report.lines)
    assert (report.failed, report.advisories) == (0, 0), log
    assert report.passed > 60, log
    states = [app.claim(i)["state"] for i in range(app.stats()["claims"])]
    assert states == ["CANCELLED", "CANCELLED", "BROKEN", "RELEASED"], log
    assert [app.hearing(i)["status"] for i in range(app.stats()["hearings"])] == [
        "VOID", "UPHELD", "MOOT", "VOID", "DENIED"
    ], log


@pytest.mark.parametrize(
    "hearing",
    [
        {"finding": "DENIED"},
        {"finding": "UNCLEAR"},
        {"finding": "UPHELD", "quote": "a sentence that is on no page anywhere"},
        {"finding": "UPHELD", "quote": UNTESTED},
        {"finding": "UPHELD", "quote": "compound QZ-7 may reduce the time to fall asleep"},
    ],
    ids=["all-denied", "all-unclear", "bad-quotes", "all-upheld", "upheld-other-sentence"],
)
def test_rehearsal_stays_sound_whatever_the_models_say(app, hearing):
    """Model surprises may only ever show up as advisories, never as ledger failures."""
    app.model.hearing = hearing
    report = run(app)
    assert report.failed == 0, "\n".join(report.lines)


def test_rehearsal_survives_lost_consensus(app):
    expected_models(app)
    report = run(app, fail_once=("admit", "hear", "restate"))
    assert report.failed == 0, "\n".join(report.lines)


def test_receipt_parsing():
    assert execution_outcome({"consensus_data": {"leader_receipt": [{"execution_result": "SUCCESS"}]}}) is True
    assert execution_outcome({"consensus_data": {"leader_receipt": [{"execution_result": "ERROR"}]}}) is False
    assert execution_outcome({"tx_execution_result_name": "FINISHED_WITH_ERROR"}) is False
    assert execution_outcome({"status_name": "UNDETERMINED"}) is None
    address = "0x" + "ab" * 20
    assert find_address({"data": {"contract_address": address}}) == address
    assert find_address({"recipient": "0x" + "0" * 40}) == ""
