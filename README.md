# Hearsay: bonded citation chains on GenLayer

A study says a compound *may* shorten sleep onset *in mice*. A press release says it helped mice.
A news story says it **cures insomnia**. Every step cites the one before, and nobody checks.

Hearsay is an Intelligent Contract that makes the person repeating a claim stand behind it, and
behind the whole chain of pages it rests on:

```
claim ──> source 1 ──> source 2 ──> … ──> root source        (1 to 4 pages)
```

Anyone can stake that one link in that chain is broken or inflated. GenLayer validators read the
sources and rule on that single point.

## Why this needs GenLayer

| Step | What the validators do | How they agree |
|---|---|---|
| **Admission** | Fetch every page, check in code that each links to the next, ask their model whether the claim is a checkable fact, seal the passages that bear on it | Sealed passages must match **word for word** |
| **Fidelity hearing** | Ask their model one narrow question about the sealed passage | Each validator judges independently and must reach the **same finding**; code checks the quoted sentence exists |
| **Living hearing** | Fetch the page as it is today: is the link still there? has the page taken its statement back? | Same finding; the quote must show a **real textual change** |
| **Restatement** | After a claim breaks, the leader writes what the source actually supports | Validators do not rewrite it, they **audit** it; code forbids figures that are not in the source sentence |

The model never moves money. It returns a bounded finding and plain code settles the ledger.

## Life of a claim

```
publish ──> DRAFT ──admit──> LIVE ──retire──> RETIRING ──release──> RELEASED (bond back)
              │                │                  │
           cancel              └──── a charge is upheld ────> BROKEN ──restate──> corrected sentence
              v
          CANCELLED

challenge ──> OPEN hearing ──hear──> UPHELD | DENIED | UNCLEAR | VOID | MOOT
                          └─expire─> EXPIRED
```

## The charges

A skeptic picks one source (`node`, 0 = the page the claim cites) and one charge.

| Charge | Meaning | Judged on | Decided by |
|---|---|---|---|
| `MAGNITUDE` | The claim states a bigger effect or number | sealed passage | model |
| `CERTAINTY` | "May" became "does" | sealed passage | model |
| `SCOPE` | Mice became people | sealed passage | model |
| `CONTRADICTS` | The source says the opposite | sealed passage | model |
| `ABSENT` | The source never addresses it (whole pages only) | sealed passage | model |
| `REVISED` | The page has since retracted or weakened the passage | today vs. sealed | code, then model |
| `SEVERED` | The page no longer links to the next source | today | code only |

Fidelity charges are judged on what was sealed, so **editing or deleting a page after the fact does
not rescue a claim**. A fidelity charge that was answered cannot be filed again.

## Money

All value enters through `deposit()` (the only payable method) and leaves through `withdraw()`.
Everything else moves internal credit, so a refused call can never strand funds.

* Bond: at least 0.001 GEN, chosen by the author.
* Stake: 20% of the bond.
* **UPHELD**: the skeptic gets the stake back plus 60% of the bond. The other 40% is burned (kept
  by the contract for ever), so an author who "catches themselves" from a second wallet still
  loses at least 40%.
* **DENIED**: the stake goes to the author.
* **UNCLEAR, VOID, MOOT, EXPIRED**: the stake goes back to the skeptic.

`stats()` exposes `deposited == withdrawn + owed + locked + burned`.

## Interface

| Method | Who | Notes |
|---|---|---|
| `deposit()` payable / `withdraw()` | anyone | credit ledger |
| `publish(text, sources, bond, notice)` | anyone | 12 to 280 characters, 1 to 4 public links, notice 60 s to 7 days |
| `admit(claim_id)` | author | non-deterministic |
| `cancel(claim_id)` | author | drafts only |
| `challenge(claim_id, node, charge)` | not the author | one open hearing per (source, charge) |
| `hear(hearing_id)` | anyone | returns the status, or `DARK` for an unreadable page |
| `expire(hearing_id)` | anyone | after 1 day + 2 × notice |
| `retire(claim_id)` / `release(claim_id)` | author / anyone | the claim stays challengeable during the notice |
| `restate(claim_id)` | anyone | once, for claims broken on a quoted sentence |
| `get_claim`, `list_claims`, `passages_of`, `get_hearing`, `hearings_of`, `credit_of`, `record_of`, `stats` | views | JSON strings |

`passages_of` shows exactly what the examiners will read, so a skeptic can study it before staking.

## Quick start

```bash
pip install -r requirements.txt
python scripts/preflight.py      # lint, schema against runner v0.6.0-rc16, tests
```

The contract targets **GenVM v0.4** (runner `v0.6.0-rc16`) on Studio v0.123 / Consensus v0.6.
`genvm-lint validate` cannot unpack v0.4 runner archives, so `scripts/abi_schema.py` validates the
contract through the SDK and writes `abi/hearsay.abi.json`.

## Deploy on Studionet

Studio UI: open <https://studio.genlayer.com>, create a contract from `contracts/hearsay.py`, and
deploy it (no constructor arguments).

Or from the terminal:

```bash
python scripts/deploy.py                      # throwaway key funded by sim_fundAccount
DEPLOYER_KEY=0x... python scripts/deploy.py   # your own funded key
```

## Live end-to-end run

The validators have to be able to read the fixture pages, so they must be public first. Push this
folder to a public GitHub repository named `hearsay` under `reza9133`, or host `fixtures/pages`
anywhere and pass `--pages-base`.

```bash
python scripts/live_e2e.py                                   # deploy and run everything
python scripts/live_e2e.py --address 0xYourContract          # reuse a deployment
python scripts/live_e2e.py --pages-base https://host/pages   # other fixture host
```

It funds three throwaway accounts, deposits, exercises refusals, a broken chain, an opinion, an
inflated claim (severed, scope, certainty, restatement), a faithful claim (revised, scope, retire,
release) and withdrawals, keeping its own ledger and comparing it with the contract after each
ruling. **HARD** checks are the contract's rules and fail the run. **ADVISORY** checks are what the
real models decided; money is verified against whatever they decided. Each step waits for
finality, so a full run takes a while. Reports land in `reports/`, keys in `.live/` (git-ignored).

Not covered live: the unreadable-page rule and hearing expiry (both take hours), and an upheld
`REVISED` charge (it needs a page to change). To try the last one by hand: admit a claim citing
`study.html`, push a version of that page with a retraction paragraph, then file `REVISED`.

## Design notes

* **A fault needs a sentence.** Outside `ABSENT`, `SEVERED` and unreachable pages, no charge is
  upheld unless the quoted sentence is found by code where it has to be.
* **Untrusted pages.** Page text cannot close a prompt tag, sources that address the examiner are
  refused at admission, and such text appearing later can never turn a ruling in the author's
  favour. The pattern list is only a tripwire; the real defence is the two points above plus
  independent validators.
* **Thin pages** (under 200 characters of text) are also fetched through the rendering browser.
  Links from both views count. A rendering that is only a browser's plain-text viewer (HTML served
  as `text/plain`, as `raw.githubusercontent.com` does) is ignored, because it shows the page's
  source, not the page.
* **Links** are compared as pages (scheme, `www`, fragment, trailing slash, parameter order and
  tracking parameters ignored). Links inside comments, scripts and attribute values do not count.

## Limitations

* Hearsay judges **fidelity to the sources, not truth**. A faithful citation of a wrong study
  survives.
* Admission needs stable pages: if validators extract different passages there is no consensus.
  List each source exactly as the previous page links to it (redirects are not followed when
  comparing).
* A long page is sealed as a 4,000-character excerpt. A qualification outside it is not seen, and
  `ABSENT` cannot be upheld on an excerpt.
* A link hidden with CSS still counts as a link.
* A page that differs on every request can keep a `REVISED` denial from reaching consensus; the
  hearing then expires and is counted in the claim's `unheard`.
* A source observed unreadable twice, at least an hour (or one notice period) apart, with no
  readable observation between, upholds the living charge.

## Tests

`pytest` runs the contract in direct mode against the pinned runner with a programmable web and
model: lifecycle, every charge and outcome, what validators accept and refuse (including forged
leader results), parser and hostile-page cases, a randomized ledger fuzzer, and a rehearsal of
the live script. `python tests/mutate.py 0 14` (then the next slices) plants 70 bugs one at a time
and demands that the suite catches each.

Direct mode mocks the web and the models; only the live run verifies behaviour on Studionet.

## Layout

```
contracts/hearsay.py     the Intelligent Contract
scripts/                 deploy, live end-to-end run, preflight, ABI schema
fixtures/pages/          public pages used by the live run (fictional content)
tests/direct/            test suite; tests/mutate.py mutation check
abi/hearsay.abi.json     generated schema
```
