#!/usr/bin/env python3
"""Live end-to-end run of Hearsay on GenLayer Studionet.

    python scripts/live_e2e.py                      # deploy, then run every scenario
    python scripts/live_e2e.py --address 0x...      # run against a deployed contract
    python scripts/live_e2e.py --pages-base URL     # serve fixtures/pages from somewhere else

The fixture pages must be public (see README). Two kinds of checks are reported:
  HARD     the contract's own rules; any failure fails the run
  ADVISORY what the real models decided; money is still verified against whatever they decided
A report is written to reports/ and rewritten after every step.
"""

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chain import Chain, ChainError  # noqa: E402

GEN = 10**18
BOND = 2 * 10**15
STAKE = BOND * 2_000 // 10_000
REWARD = BOND * 6_000 // 10_000
NOTICE = 60
DEPOSIT = {"author": GEN // 20, "skeptic": GEN // 33}
MAX_NET_FEE = 10**16
PEOPLE = ("author", "skeptic", "stranger")
FIXTURES = ("study.html", "press.html", "news.html", "detour.html")
DEFAULT_PAGES = "https://raw.githubusercontent.com/reza9133/hearsay/main/fixtures/pages"

INFLATED = "Compound QZ-7 cures insomnia in humans."
FAITHFUL = "In a trial with 40 mice, compound QZ-7 may reduce the time to fall asleep by about 12 percent."
OPINION = "Compound QZ-7 is the most delightful idea anyone has ever had."
FIGURE = re.compile(r"(?<![\w.,-])\d+(?:[.,]\d+)*(?![\w-])")


class Report:
    def __init__(self, folder):
        self.folder, self.lines, self.failed, self.advisories, self.passed = folder, [], 0, 0, 0
        self.stamp = time.strftime("%Y%m%d-%H%M%S")

    def say(self, line):
        print(line, flush=True)
        self.lines.append(line)
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f"hearsay-e2e-{self.stamp}.md").write_text(
                "# Hearsay live run\n\n```\n" + "\n".join(self.lines) + "\n```\n", encoding="utf-8"
            )

    def check(self, name, ok, detail="", hard=True):
        if ok:
            self.passed += 1
            self.say(f"  PASS      {name}")
        elif hard:
            self.failed += 1
            self.say(f"  FAIL      {name}  {detail}")
        else:
            self.advisories += 1
            self.say(f"  ADVISORY  {name}  {detail}")
        return bool(ok)


class Scenario:
    def __init__(self, chain, report, pages):
        self.chain, self.report = chain, report
        self.pages = pages.rstrip("/")
        self.credit = {p: self.credit_of(p) for p in PEOPLE}  # second ledger, kept here

    # ---- reading -----------------------------------------------------------

    def view(self, function, *args):
        return json.loads(self.chain.read(function, list(args)))

    def credit_of(self, who):
        return int(self.chain.read("credit_of", [self.chain.address(who)]))

    def url(self, name):
        return f"{self.pages}/{name}"

    # ---- writing -----------------------------------------------------------

    def call(self, who, function, args, value=0):
        tx = self.chain.write(who, function, args, value)
        outcome = "returned" if tx.ok else "reverted" if tx.reverted else "no result"
        self.report.say(f"  tx {who}.{function} -> {outcome} {tx.status} {tx.seconds}s {tx.hash} {tx.note}".rstrip())
        return tx

    def refused(self, who, function, args, why):
        before = self.view("stats")
        tx = self.call(who, function, args)
        self.report.check(f"refused: {why}", tx.reverted and not tx.ok, f"(tx {tx.status} {tx.note})")
        self.report.check(f"refused call changed nothing: {why}", self.view("stats") == before)

    def deposit(self, who, amount):
        before = self.credit_of(who)
        tx = self.call(who, "deposit", [], value=amount)
        after = self.credit_of(who)
        self.report.check(f"{who} deposit credited", after == before + amount, f"{before} -> {after} ({tx.note})")
        self.credit[who] = after

    def publish(self, claim, sources):
        count = self.view("stats")["claims"]
        self.call("author", "publish", [claim, sources, BOND, NOTICE])
        for row in self.view("list_claims", 0, 5):
            if row["id"] >= count and row["text"] == claim and row["state"] == "DRAFT":
                self.credit["author"] -= BOND
                self.report.check(f"claim {row['id']} drafted, bond locked",
                                  self.credit_of("author") == self.credit["author"])
                return row["id"]
        self.report.check("claim drafted", False, claim)
        return None

    def admit(self, cid, tries=3):
        """Model and consensus trouble leaves the draft untouched, so it is safe to retry."""
        row = self.view("get_claim", cid)
        for _ in range(tries):
            self.call("author", "admit", [cid])
            row = self.view("get_claim", cid)
            if row["state"] != "DRAFT" or row["note"]:
                break
            self.report.say("  (no ruling on admission yet, retrying)")
        self.report.say(f"  claim {cid}: {row['state']} {row['note']}")
        return row

    def challenge(self, cid, node, charge):
        self.call("skeptic", "challenge", [cid, node, charge])
        for row in self.view("hearings_of", cid):
            if row["node"] == node and row["charge"] == charge and row["status"] == "OPEN":
                self.credit["skeptic"] -= STAKE
                self.report.check(f"hearing {row['id']} open ({charge} at source {node + 1}), stake locked",
                                  self.credit_of("skeptic") == self.credit["skeptic"])
                return row["id"]
        self.report.check(f"challenge {charge} filed", False)
        return None

    def hear(self, hid, tries=3):
        row = self.view("get_hearing", hid)
        for _ in range(tries):
            self.call("stranger", "hear", [hid])
            row = self.view("get_hearing", hid)
            if row["status"] != "OPEN":
                break
            self.report.say("  (no ruling yet, retrying)")
        status = row["status"]
        self.report.say(f"  hearing {hid}: {status} | quote: {row['quote']!r} | note: {row['note']!r}")
        if not self.report.check(f"hearing {hid} reached a ruling", status != "OPEN", hard=False):
            return status
        if status == "UPHELD":
            self.credit["skeptic"] += STAKE + REWARD
        elif status == "DENIED":
            self.credit["author"] += STAKE
        else:
            self.credit["skeptic"] += STAKE
        for who in ("author", "skeptic"):
            actual = self.credit_of(who)
            self.report.check(f"{who} credit after {status}", actual == self.credit[who],
                              f"expected {self.credit[who]}, got {actual}")
        return status

    # ---- the scenarios -------------------------------------------------------

    def run(self):
        steps = (self.refusals, self.broken_chain, self.opinion, self.inflated, self.faithful,
                 self.withdrawals, self.books)
        for step in steps:
            self.report.say(f"\n== {step.__name__.replace('_', ' ')}")
            try:
                step()
            except Exception as error:  # one scenario must not hide the others
                self.report.check(f"{step.__name__} completed", False, f"{type(error).__name__}: {error}")

    def refusals(self):
        self.deposit("author", DEPOSIT["author"])
        self.deposit("skeptic", DEPOSIT["skeptic"])
        good = [self.url("study.html")]
        self.refused("author", "publish", [INFLATED, ["https://127.0.0.1/x"], BOND, NOTICE], "private address")
        self.refused("author", "publish", [INFLATED, good, 1000, NOTICE], "bond below the minimum")
        self.refused("stranger", "publish", [INFLATED, good, BOND, NOTICE], "no credit")
        self.refused("stranger", "withdraw", [], "nothing to withdraw")

    def broken_chain(self):
        cid = self.publish(INFLATED, [self.url("detour.html"), self.url("study.html")])
        if cid is None:
            return
        row = self.admit(cid)
        self.report.check("a chain with a missing link is not admitted",
                          row["state"] == "DRAFT" and "does not link" in row["note"], str(row))
        self.refused("skeptic", "challenge", [cid, 0, "SCOPE"], "challenging a draft")
        self.call("author", "cancel", [cid])
        if self.report.check("draft cancelled", self.view("get_claim", cid)["state"] == "CANCELLED"):
            self.credit["author"] += BOND
        self.report.check("bond returned", self.credit_of("author") == self.credit["author"])

    def opinion(self):
        cid = self.publish(OPINION, [self.url("study.html")])
        if cid is None:
            return
        row = self.admit(cid)
        self.report.check("an opinion is not admitted", row["state"] == "DRAFT", str(row["note"]), hard=False)
        if row["state"] == "DRAFT":
            self.call("author", "cancel", [cid])
            if self.view("get_claim", cid)["state"] == "CANCELLED":
                self.credit["author"] += BOND

    def inflated(self):
        cid = self.publish(INFLATED, [self.url("news.html"), self.url("press.html"), self.url("study.html")])
        if cid is None:
            return
        row = self.admit(cid)
        if not self.report.check("the inflated claim is admitted", row["state"] == "LIVE", row["note"]):
            return
        sealed = self.view("passages_of", cid)
        self.report.check("three passages sealed", len(sealed) == 3 and "may reduce" in sealed[2]["text"])
        self.refused("author", "challenge", [cid, 2, "SCOPE"], "own claim")

        severed = self.challenge(cid, 0, "SEVERED")
        if severed is not None:
            self.report.check("an intact link is VOID", self.hear(severed) == "VOID")

        scope = self.challenge(cid, 2, "SCOPE")
        certainty = self.challenge(cid, 2, "CERTAINTY")
        if scope is None or certainty is None:
            return
        self.refused("skeptic", "challenge", [cid, 2, "SCOPE"], "already waiting for a hearing")
        first = self.hear(scope)
        self.report.check("mice stated about humans is upheld", first == "UPHELD", first, hard=False)
        second = self.hear(certainty)
        row = self.view("get_claim", cid)
        if first == "UPHELD":
            self.report.check("the other hearing is moot", second == "MOOT", second)
            self.report.check("claim is broken", row["state"] == "BROKEN")
            self.restate(cid, scope)
        elif second == "UPHELD":
            self.restate(cid, certainty)

    def restate(self, cid, hid):
        quote = self.view("get_hearing", hid)["quote"]
        for _ in range(3):
            self.call("stranger", "restate", [cid])
            text = self.view("get_claim", cid)["restatement"]
            if text:
                break
        self.report.say(f"  restatement: {text!r}")
        if self.report.check("validators agreed on a restatement", bool(text), hard=False):
            self.report.check("restatement carries no invented figure",
                              set(FIGURE.findall(text)) <= set(FIGURE.findall(quote)), f"{text} / {quote}")
            self.refused("stranger", "restate", [cid], "already restated")

    def faithful(self):
        cid = self.publish(FAITHFUL, [self.url("study.html")])
        if cid is None:
            return
        row = self.admit(cid)
        if not self.report.check("the faithful claim is admitted", row["state"] == "LIVE", row["note"]):
            return
        unchanged = self.challenge(cid, 0, "REVISED")
        if unchanged is not None:
            self.report.check("an unchanged page is VOID", self.hear(unchanged) == "VOID")
        scope = self.challenge(cid, 0, "SCOPE")
        if scope is not None:
            ruling = self.hear(scope)
            self.report.check("a faithful claim survives the challenge", ruling == "DENIED", ruling, hard=False)
            if ruling == "DENIED":
                self.refused("skeptic", "challenge", [cid, 0, "SCOPE"], "charge already answered")
        if self.view("get_claim", cid)["state"] != "LIVE":
            return
        self.call("author", "retire", [cid])
        row = self.view("get_claim", cid)
        if not self.report.check("claim is retiring", row["state"] == "RETIRING"):
            return
        self.refused("stranger", "release", [cid], "notice period not over")
        self.chain.sleep_until(row["retire_at"] + 15, "the notice period")
        if row["open_hearings"]:
            self.report.check("no hearing left open before release", False, str(row), hard=False)
            return
        self.call("stranger", "release", [cid])
        if self.report.check("bond released", self.view("get_claim", cid)["state"] == "RELEASED"):
            self.credit["author"] += BOND
        self.report.check("author credit after release", self.credit_of("author") == self.credit["author"])

    def withdrawals(self):
        for who in ("author", "skeptic"):
            amount = self.credit_of(who)
            if amount == 0:
                continue
            address = self.chain.address(who)
            before = self.chain.balance(address)
            tx = self.call(who, "withdraw", [])
            self.report.check(f"{who} withdraw returned", tx.ok, tx.note)
            self.report.check(f"{who} credit cleared", self.credit_of(who) == 0)
            gained = 0
            for _ in range(36):  # the transfer is sent when the transaction finalizes
                gained = self.chain.balance(address) - before
                if 0 <= amount - gained <= MAX_NET_FEE:
                    break
                self.chain.sleep_until(self.chain.now() + 5, "the transfer to arrive")
            self.report.check(f"{who} received the credit less network fees",
                              0 <= amount - gained <= MAX_NET_FEE, f"credit {amount}, gained {gained}")
            self.credit[who] = 0

    def books(self):
        stats = self.view("stats")
        self.report.say(f"  {stats}")
        self.report.check("ledger balances", stats["balanced"] is True)
        claims = [self.view("get_claim", i) for i in range(stats["claims"])]
        hearings = [self.view("get_hearing", i) for i in range(stats["hearings"])]
        locked = sum(int(c["bond"]) for c in claims if c["state"] in ("DRAFT", "LIVE", "RETIRING"))
        locked += sum(int(h["stake"]) for h in hearings if h["status"] == "OPEN")
        self.report.check("locked money matches claims and hearings", int(stats["locked"]) == locked,
                          f"{stats['locked']} vs {locked}")
        held = self.chain.balance(self.chain.contract)
        need = int(stats["owed"]) + int(stats["locked"]) + int(stats["burned"])
        self.report.check("contract balance covers the books", held >= need, f"{held} < {need}", hard=False)


def check_pages(base):
    """Fail before spending anything if validators could not read the fixtures."""
    for name in FIXTURES:
        url = f"{base.rstrip('/')}/{name}"
        local = (ROOT / "fixtures" / "pages" / name).read_text(encoding="utf-8").split()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": "hearsay-e2e"}), timeout=30) as r:
                served = r.read().decode("utf-8", errors="replace").split()
        except Exception as error:
            raise ChainError(
                f"Cannot read {url}: {error}\nPush this repository to GitHub (public), or host "
                "fixtures/pages anywhere and pass --pages-base."
            )
        if served != local:
            raise ChainError(f"{url} differs from the local fixture. Push the latest files first.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", help="use this deployed contract instead of deploying")
    parser.add_argument("--pages-base", default=DEFAULT_PAGES)
    parser.add_argument("--rpc", help="custom RPC endpoint")
    parser.add_argument("--wait", type=int, default=900, help="seconds to wait for each transaction")
    args = parser.parse_args()

    state_file = ROOT / ".live" / "state.json"
    state_file.parent.mkdir(exist_ok=True)
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    report = Report(ROOT / "reports")
    try:
        check_pages(args.pages_base)
        chain = Chain(state, PEOPLE, rpc_url=args.rpc, wait_seconds=args.wait)
        state_file.write_text(json.dumps(state, indent=2))  # keys saved before funding
        report.say(f"endpoint {chain.rpc_url} | fees required: {chain.fees_required}")
        for who in PEOPLE:
            chain.fund(who, 5 * GEN)
            report.say(f"funded {who} {chain.address(who)}")
        if args.address:
            chain.contract = args.address
        else:
            code = (ROOT / "contracts" / "hearsay.py").read_text(encoding="utf-8")
            chain.deploy("author", code)
        state["contract"] = chain.contract
        state_file.write_text(json.dumps(state, indent=2))
        report.say(f"contract {chain.contract}")
        Scenario(chain, report, args.pages_base).run()
    except (ChainError, KeyboardInterrupt) as error:
        report.check("run completed", False, str(error))
    report.say(f"\n{report.passed} passed, {report.failed} hard failures, {report.advisories} advisory")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
