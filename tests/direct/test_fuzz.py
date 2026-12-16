"""Random lives of many claims, checked after every step against a second ledger kept here."""

import random

import pytest

from conftest import (
    BOND, CHAIN, CLAIM, NEWS, NEWS_URL, PRESS, PRESS_URL, REWARD, STAKE, STUDY, STUDY_SENTENCE,
    STUDY_URL,
)

PAGES = {
    NEWS_URL: [NEWS, NEWS.replace("cures", "may help"), "<p>This story was taken down by the editors today.</p>"],
    PRESS_URL: [PRESS, PRESS.replace(f'<a href="{STUDY_URL}">published study</a>', "published study")],
    STUDY_URL: [STUDY, STUDY.replace(STUDY_SENTENCE, "The trial was inconclusive."),
                STUDY.replace("<h1>", "<p>Retraction: the result could not be reproduced.</p><h1>")],
}
QUOTES = [
    "The compound has not been tested in humans.", STUDY_SENTENCE, "Retraction: the result could not be reproduced.",
    "New compound QZ-7 cures insomnia, researchers show.", "nothing like this is on any page",
]
CHARGES = ["SEVERED", "REVISED", "ABSENT", "CONTRADICTS", "MAGNITUDE", "CERTAINTY", "SCOPE"]


def reply(rng):
    return {"finding": rng.choice(["UPHELD", "DENIED", "DENIED", "UNCLEAR"]), "quote": rng.choice(QUOTES)}


@pytest.mark.parametrize("seed", range(12))
def test_random_history_keeps_the_books(app, seed):
    rng = random.Random(seed)
    app.fund(app.fourth)
    people = [app.author, app.skeptic, app.other, app.fourth]
    index = {bytes(p): i for i, p in enumerate(people)}
    credit = [10 * BOND] * 4
    claims, hearings = [], []  # (author index, state), (claim id, skeptic index, open)
    outcomes = set()

    def refused(call):
        """A refused call must be a deliberate refusal and must change nothing."""
        before = app.stats(), [app.claim(i) for i in range(len(claims))]
        try:
            return False, call()
        except Exception as e:
            assert "[EXPECTED]" in str(e), repr(e)
            assert (app.stats(), [app.claim(i) for i in range(len(claims))]) == before
            return True, None

    for _step in range(220):
        who = rng.randrange(4)
        actor = people[who]
        action = rng.choices(
            ["publish", "admit", "cancel", "retire", "release", "challenge", "hear", "expire",
             "wait", "withdraw", "deposit", "mutate"],
            weights=[9, 12, 2, 3, 6, 18, 20, 4, 5, 2, 3, 10],
        )[0]
        cid = rng.randrange(len(claims)) if claims else 0
        hid = rng.randrange(len(hearings)) if hearings else 0
        app.model.admission = {"checkable": rng.random() < 0.9}
        app.model.hearing = reply(rng)
        app.model.revision = reply(rng)

        if action == "publish":
            chain = rng.choice([CHAIN, CHAIN[1:], CHAIN[2:]])
            no, new = refused(lambda: app.publish(sources=chain, who=actor, notice=rng.choice([60, 600])))
            if not no:
                assert new == len(claims)
                claims.append(who)
                credit[who] -= BOND
        elif action in ("admit", "cancel", "retire") and claims:
            actor = people[claims[cid]] if rng.random() < 0.85 else actor
            no, _ = refused(lambda: getattr(app.by(actor), action)(cid))
            if not no and action == "cancel":
                credit[claims[cid]] += BOND
        elif action == "release" and claims:
            no, _ = refused(lambda: app.by(actor).release(cid))
            if not no:
                credit[claims[cid]] += BOND
        elif action == "challenge" and claims:
            open_ids = [i for i in range(len(claims)) if app.claim(i)["state"] in ("LIVE", "RETIRING")]
            if open_ids and rng.random() < 0.9:
                cid = rng.choice(open_ids)
            node, charge = rng.randrange(len(app.claim(cid)["sources"])), rng.choice(CHARGES)
            no, new = refused(lambda: app.challenge(cid, node, charge, who=actor))
            if not no:
                assert new == len(hearings)
                hearings.append((cid, who))
                credit[who] -= STAKE
        elif action in ("hear", "expire") and hearings:
            open_h = [i for i in range(len(hearings)) if app.hearing(i)["status"] == "OPEN"]
            if open_h and rng.random() < 0.9:
                hid = rng.choice(open_h)
            method = getattr(app.by(actor), action)
            no, status = refused(lambda: method(hid))
            if not no and status != "DARK":
                c, skeptic = hearings[hid]
                outcomes.add(status)
                assert app.hearing(hid)["status"] == status
                if status == "UPHELD":
                    credit[skeptic] += STAKE + REWARD
                elif status == "DENIED":
                    credit[claims[c]] += STAKE
                else:
                    credit[skeptic] += STAKE
        elif action == "wait":
            app.later(rng.choice([30, 61, 601, 3601, 90000]))
        elif action == "withdraw":
            no, sent = refused(lambda: app.by(actor).withdraw())
            if not no:
                assert sent == credit[who]
                credit[who] = 0
        elif action == "deposit":
            app.fund(actor, BOND * 3)
            credit[who] += BOND * 3
        elif action == "mutate":
            url = rng.choice(list(PAGES))
            if rng.random() < 0.15:
                app.web.drop(url)
            else:
                app.web.set(url, rng.choice(PAGES[url]))
            if rng.random() < 0.5:
                for u, versions in PAGES.items():
                    app.web.set(u, versions[0])

        assert [app.credit(p) for p in people] == credit, (seed, _step, action)
        if _step % 20 == 19:
            app.books()

    app.books()
    assert claims and hearings
