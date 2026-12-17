"""Mutation check: plant one bug at a time in the contract and demand that the suite notices.

    python tests/mutate.py            # all mutants
    python tests/mutate.py 0 20       # a slice
"""

import concurrent.futures as futures
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "contracts" / "hearsay.py").read_text(encoding="utf-8")

# (name, original, mutated) - every original must occur exactly once
MUTANTS = [
    ("stake rate", "STAKE_BPS = 2_000", "STAKE_BPS = 1_000"),
    ("reward rate", "REWARD_BPS = 6_000", "REWARD_BPS = 10_000"),
    ("zero deposit", 'value > 0, "Attach', 'value >= 0, "Attach'),
    ("withdraw keeps credit", "self.credits[key] = gl.u256(0)", "self.credits[key] = gl.u256(amount)"),
    ("withdraw not counted", "self.withdrawn = gl.u256(int(self.withdrawn) + amount)", "pass"),
    ("lock without funds", "_require(have >= amount", "_require(have >= 0"),
    ("lock keeps owed", "self.owed = gl.u256(int(self.owed) - amount)\n        self.locked", "self.locked"),
    ("short claim", "MIN_CLAIM <= len(text)", "0 <= len(text)"),
    ("steering claim", "_require(not _steers(text), ", "_require(True, "),
    ("duplicate sources", "len({_page_key(x) for x in links}) == len(links)", "True"),
    ("any url", "_require(_public_url(link)", "_require(True"),
    ("short notice", "MIN_NOTICE <= notice <= MAX_NOTICE", "0 <= notice <= MAX_NOTICE"),
    ("tiny bond", "MIN_BOND <= bond <= MAX_BOND", "0 <= bond <= MAX_BOND"),
    ("ip hosts", "if any(all(x.isdigit()", "if False and any(all(x.isdigit()"),
    ("admit not author", 'c = self._claim(claim_id)\n        self._author_only(c)\n        _require(c.state == DRAFT, "Only a draft can be admitted.")',
     'c = self._claim(claim_id)\n        _require(c.state == DRAFT, "Only a draft can be admitted.")'),
    ("admit twice", '_require(c.state == DRAFT, "Only a draft can be admitted.")', "pass"),
    ("cancel live", '_require(c.state == DRAFT, "Only a draft can be cancelled.")', "pass"),
    ("chain unchecked", "if _page_key(sources[i + 1]) not in pages[i][1]:", "if False:"),
    ("opinions admitted", 'elif not found["checkable"]:', "elif False:"),
    ("steered source admitted", "if _steers(page[0]):", "if False:"),
    ("release early", "_now() >= int(c.retire_at)", "True"),
    ("release with hearings", "int(c.open_hearings) == 0", "True"),
    ("release twice", '_require(c.state == RETIRING, "The claim is not retiring.")', "pass"),
    ("challenge after notice", "c.state == RETIRING and now < int(c.retire_at)", "c.state == RETIRING"),
    ("self challenge", '_require(skeptic != c.author', '_require(True'),
    ("root severed", "charge != SEVERED or node < len(c.sources) - 1", "True"),
    ("double filing", "int(docket.open_ref) == 0", "True"),
    ("closed docket ignored", "_require(not docket.closed", "_require(True"),
    ("hear twice", 'h = self._hearing(hearing_id)\n        _require(h.status == OPEN, "This hearing is closed.")\n        c = self.claims[int(h.claim_id)]\n        now = _now()\n        if c.state == BROKEN:\n            return self._settle(hearing_id, MOOT, "", "Another charge broke the claim first.", now)\n        _require(now < int(h.expires)',
     'h = self._hearing(hearing_id)\n        c = self.claims[int(h.claim_id)]\n        now = _now()\n        if c.state == BROKEN:\n            return self._settle(hearing_id, MOOT, "", "Another charge broke the claim first.", now)\n        _require(now < int(h.expires)'),
    ("hear expired", "_require(now < int(h.expires)", "_require(True"),
    ("expire early", "_require(now >= int(h.expires)", "_require(True"),
    ("first dark slashes", "if int(h.dark_at) == 0:", "if False:"),
    ("no dark floor", "max(int(c.notice), MIN_DARK_GAP)", "int(c.notice)"),
    ("dark never resets", 'h.dark_at = gl.u64(0)\n        if kind == "LINK":', 'if kind == "LINK":'),
    ("linked slashes", 'if found["linked"]:', 'if not found["linked"]:'),
    ("revised denial forgotten", "docket.answered.append(seal)", "pass"),
    ("fidelity denial forgotten", "docket.closed = True", "docket.closed = False"),
    ("unclear never closes", "MAX_UNCLEAR = 3", "MAX_UNCLEAR = 99"),
    ("unverified quote", "elif not _quoted(quote, _fold(job[\"passage\"])):", "elif False:"),
    ("absence from excerpt", 'if not job["whole"]:', "if False:"),
    ("unchanged page judged", 'if after == job["before"] or seal in job["answered"]:', 'if seal in job["answered"]:'),
    ("revision unanchored", "if finding == UPHELD and not _marks_change(quote, *texts):", "if False:"),
    ("vanished ignored", "return (q in before and q not in page) or (q in after and q not in before)",
     "return (q in after and q not in before)"),
    ("unchanged counts as change", "return (q in before and q not in page) or (q in after and q not in before)",
     "return q in before or q in after"),
    ("steered denial", "if finding == DENIED and _steers(text):", "if False:"),
    ("validator: any finding", 'if theirs.get("finding") != mine["finding"]:', "if False:"),
    ("validator: any quote", 'return _quoted(theirs["quote"], _fold(job["passage"]))', "return True"),
    ("validator: quote on denial", 'return theirs["quote"] == ""\n\n\ndef _accepts_visit', 'return True\n\n\ndef _accepts_visit'),
    ("validator: any passages", 'for key in ("checkable", "passages", "complete"):', 'for key in ("checkable", "complete"):'),
    ("validator: any checkable", 'for key in ("checkable", "passages", "complete"):', 'for key in ("passages", "complete"):'),
    ("validator: any node", 'return theirs.get("node") == mine["node"]', "return True"),
    ("validator: any link", 'return theirs.get("linked") is mine["linked"]', "return True"),
    ("validator: any seal", 'return theirs["quote"] == "" and seal == mine["seal"]', 'return theirs["quote"] == ""'),
    ("validator: any revision quote", 'return _marks_change(theirs["quote"], *texts)', "return True"),
    ("validator: any kind", 'if not isinstance(theirs, dict) or theirs.get("kind") != mine["kind"]:\n        return False\n    kind = mine["kind"]',
     'if not isinstance(theirs, dict):\n        return False\n    kind = mine["kind"]'),
    ("review ignored", '.get("faithful")) is True', '.get("faithful")) is not None'),
    ("invented figures", "and _numbers(text) <= _numbers(quote)", ""),
    ("restate twice", '_require(c.restatement == "", ', "_require(True, "),
    ("survived not counted", "c.survived = gl.u32(int(c.survived) + 1)", "pass"),
    ("denied pays skeptic", "self._unlock(c.author, stake)", "self._unlock(h.skeptic, stake)"),
    ("burn not booked", "self.burned = gl.u256(int(self.burned) + (bond - reward))", "pass"),
    ("broken stays live", "c.state = BROKEN", "c.state = c.state"),
    ("open count kept", "c.open_hearings = gl.u32(int(c.open_hearings) - 1)", "pass"),
    ("docket stays busy", ".open_ref = gl.u32(0)", ".open_ref = gl.u32(hearing_id + 1)"),
    ("moot skipped", 'if c.state == BROKEN:\n            return self._settle(hearing_id, MOOT, "", "Another charge broke the claim first.", now)\n        _require(now < int(h.expires)',
     '_require(now < int(h.expires)'),
    ("render drops links", "page = (text, page[1] | rendered[1])", "page = (text, rendered[1])"),
    ("plain-text viewer trusted", "if _TEXT_VIEWER.search(shown[:_VIEWER_SCAN]) is None:", "if True:"),
    ("comments read", 'if raw.startswith("<!--", j):', "if False:"),
    ("scripts read", "name in _SKIP_BLOCKS", "name in ()"),
    ("quoted bracket ends tag", 'if raw[k] != "=":', "if True:"),
    ("error page read", "if not 200 <= int(res.status) < 300:", "if False:"),
    ("angle brackets kept", '"<": "(", ">": ")",', ""),
]


# quick, targeted files first: -x stops at the first failure, the slow fuzzer runs last
ORDER = [f"tests/direct/test_{n}.py" for n in ("hearing", "consensus", "lifecycle", "text", "fuzz")]


def run(item):
    name, original, mutated = item
    if SOURCE.count(original) != 1:
        return name, f"BAD MUTANT ({SOURCE.count(original)} matches)"
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "hearsay.py"
        target.write_text(SOURCE.replace(original, mutated), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *ORDER],
            cwd=ROOT, env={**os.environ, "CONTRACT_PATH": str(target)}, capture_output=True, text=True,
            timeout=280,
        )
    return name, "caught" if done.returncode != 0 else "SURVIVED"


if __name__ == "__main__":
    lo, hi = (int(x) for x in sys.argv[1:3]) if len(sys.argv) > 2 else (0, len(MUTANTS))
    results = []
    with futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        for name, verdict in pool.map(run, MUTANTS[lo:hi]):
            results.append((name, verdict))
            print(f"{verdict:10} {name}", flush=True)
    print(f"{sum(v == 'caught' for _n, v in results)}/{len(results)} mutants caught")
