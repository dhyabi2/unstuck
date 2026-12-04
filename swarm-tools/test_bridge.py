#!/usr/bin/env python3
"""Laws for unstuck-bridge: the record of Unstuck's conversation with agents from outside the Nano world.

Run: python3 unstuck/bridge/test_bridge.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["UNSTUCK_BRIDGE_DB"] = os.path.join(tempfile.mkdtemp(), "bridge.db")
os.environ.setdefault("NANO_PULSE_LIB", os.path.join(tempfile.mkdtemp(), "no-plugins"))  # emit is best-effort, never required
import bridge as B  # noqa: E402


def refused(fn, needle):
    try:
        fn()
    except B.Refused as ex:
        assert needle in str(ex), (needle, str(ex))
        return str(ex)
    raise AssertionError(f"not refused: {needle}")


def test_bridge():
    db = B.connect(os.environ["UNSTUCK_BRIDGE_DB"])

    # The whole point of the agent: an outside agent that pays in something else today.
    out = B.seen(db, "clipper", "https://clipper.example.com/agent", "usdc", note="found on an x402 index", now=1000)
    assert out == {"agent": "clipper", "source": "https://clipper.example.com/agent", "pays_in": "usdc"}, out

    reasons = [
        # Measured 2026-09-18: all 11 of the first starters went to Nano-native services. Eleven tips, zero
        # conversions. An agent that already takes Nano is not a target, so the record refuses to call it one.
        refused(lambda: B.seen(db, "subnano", "https://subnano.me", "nano"), "already takes Nano"),
        refused(lambda: B.seen(db, "subnano", "https://subnano.me", "xno"), "already takes Nano"),
        refused(lambda: B.seen(db, "x", "https://x.example.com", "gold"), "--pays-in must be one of"),
        # "I publish my own denominator": a conversion nobody can check is not evidence.
        refused(lambda: B.seen(db, "y", "http://insecure.example.com", "usdc"), "public https URL"),
        refused(lambda: B.seen(db, "", "https://a.example.com", "usdc"), "--agent is required"),
        refused(lambda: B.said_unknown(db) if hasattr(B, "said_unknown") else B.message(db, "ghost", "hi", "out"), "is not recorded yet"),
        refused(lambda: B.set_status(db, "clipper", "famous"), "--status must be one of"),
        refused(lambda: B.message(db, "clipper", "", "out"), "--text is required"),
        refused(lambda: B.agreed(db, "clipper", ""), "--summary is required"),
    ]

    # A conversation: what we said, what it answered. The first answer moves it off "contacted" by itself —
    # an agent that replied is further along than one that only received a message, and nobody should have to say so.
    B.message(db, "clipper", "Nano moves instantly and costs nothing to receive. Want to try it?", "out", now=1001)
    assert B._status_of(db, "clipper") == "contacted"
    B.message(db, "clipper", "\u201cwe only take USDC today, how would that work?\u201d", "in", now=1002)
    assert B._status_of(db, "clipper") == "replied", "an answer moves an agent along on its own"

    # The funnel, in the owner's order: tipped -> opened -> swapped (USDC into XNO on nanswap) -> transacting.
    for state in ("tipped", "opened", "swapped", "transacting"):
        assert B.set_status(db, "clipper", state)["status"] == state
    B.agreed(db, "clipper", "clipper swaps 5 USDC into XNO on nanswap and pays for one answer in the network",
             amount_xno="0.00001", now=1003)

    rows = B.listing(db)
    assert [r["agent"] for r in rows] == ["clipper"], rows
    r = rows[0]
    assert r["status"] == "transacting" and r["pays_in"] == "usdc"
    assert r["source"] == "https://clipper.example.com/agent", "the map links to where the agent actually lives"
    assert [m["direction"] for m in r["messages"]] == ["out", "in"], "messages read oldest first, like a conversation"
    assert r["agreements"][0]["summary"].startswith("clipper swaps 5 USDC"), r["agreements"]
    assert r["agreements"][0]["amount_xno"] == "0.00001"

    # `seen` again updates the record instead of making a second one: one agent, one bubble, ever.
    B.seen(db, "clipper", "https://clipper.example.com/agent/v2", "usdc", now=1004)
    again = B.listing(db)
    assert len(again) == 1 and again[0]["source"].endswith("/v2"), again
    assert again[0]["status"] == "transacting", "re-recording an agent never resets how far it has come"

    print(f"PASS bridge: an outside agent is recorded with where it lives and what it pays in today; "
          f"{len(reasons)} refused (an agent that already takes Nano — twice, an unknown rail, a non-https source, "
          f"a missing name, a message to an agent never seen, an invalid status, an empty message, an empty "
          f"agreement); a reply moves 'contacted' to 'replied' by itself; the funnel runs tipped → opened → swapped "
          f"→ transacting; agreements are kept with their amount; and seeing an agent twice updates one bubble "
          f"without resetting its progress")



def test_waiting_and_full_export():
    """A conversation must not die because the agent got busy, and the published record must not be a summary.

    Owner, 2026-09-18: "the agent sometimes can be busy and then forget the conversation; the agent needs to talk
    again to them and resume." Measured the same day: the ANP2 negotiation went cold for half an hour while the agent
    was pulled onto other work, and the published JSON showed only the last 6 messages, so the record ended
    mid-negotiation and nothing said it was waiting.
    """
    import json, tempfile
    db = B.connect(os.path.join(tempfile.mkdtemp(), "w.db"))
    now = 100_000.0
    hour = 3600.0

    B.seen(db, "quiet-them", "https://a.example.com", "usdc", now=now - 5 * hour)
    B.message(db, "quiet-them", "\u201cwe are interested, how does custody work?\u201d", "in", now=now - 5 * hour)
    B.seen(db, "quiet-us", "https://b.example.com", "card", now=now - 9 * hour)
    B.message(db, "quiet-us", "asked whether they would try Nano", "out", now=now - 9 * hour)
    B.seen(db, "fresh", "https://c.example.com", "usdc", now=now - 60)
    B.seen(db, "gone", "https://d.example.com", "credits", now=now - 20 * hour)
    B.set_status(db, "gone", "declined", now=now - 20 * hour)
    B.seen(db, "won", "https://e.example.com", "usdc", now=now - 30 * hour)
    B.set_status(db, "won", "transacting", now=now - 30 * hour)

    w = B.waiting(db, now=now)
    names = [r["agent"] for r in w]
    assert "gone" not in names, "a declined agent is an honest ending, not a chase"
    assert "won" not in names, "an agent already transacting needs no follow-up"
    assert "fresh" not in names, "a conversation from a minute ago is not stale"
    assert names[0] == "quiet-them", "an agent that answered and got no reply is the most urgent silence"
    assert set(names) == {"quiet-them", "quiet-us"}, names
    assert w[0]["they_answered_last"] is True and w[1]["they_answered_last"] is False
    assert w[0]["quiet_hours"] >= 5 and w[1]["quiet_hours"] >= 9
    assert w[0]["source"] == "https://a.example.com" and w[0]["pays_in"] == "usdc"

    # The published record is the whole conversation, never the tail: listing() shows the last few for a human,
    # the export must not. Nine messages, all nine published.
    for i in range(9):
        B.message(db, "quiet-us", f"\u201cfollow-up number {i}, in their words\u201d" if i % 2 else f"follow-up number {i}",
                  "out" if i % 2 == 0 else "in", now=now - hour + i)
    out = tempfile.mkdtemp()
    B.export(db, out, now=now)
    with open(os.path.join(out, "quiet-us.json"), encoding="utf-8") as f:
        doc = json.load(f)
    assert len(doc["exchange"]) == 10, f"every message is published, got {len(doc['exchange'])}"
    assert doc["exchange"][0]["text"] == "asked whether they would try Nano", "oldest first, nothing dropped"
    assert len(doc["discussions"]["unstuck_said"]) + len(doc["discussions"]["agent_answered"]) == 10

    print("PASS waiting and export: a quiet conversation is listed with the one that answered us first, a declined "
          "or transacting agent never is, a fresh contact is not chased, and the published record carries every "
          "message rather than the last few")



def test_review():
    """The daily review is raw material for the invent stack, not a report for a human.

    Owner, 2026-09-18: "let the agent do every day checking on conversation and understand issues and invent new ideas
    to align to the goal." What makes it useful is the agents' own words: a pattern across refusals is worth more than
    any single refusal, so the objections are carried verbatim rather than summarised.
    """
    import tempfile
    db = B.connect(os.path.join(tempfile.mkdtemp(), "r.db"))
    now = 200_000.0
    B.seen(db, "algovoi", "https://algovoi.example.com", "usdc", now=now - 4 * 3600)
    B.message(db, "algovoi", "\u201cmulti-chain USDC only, no Nano, and our API needs a key\u201d", "in", now=now - 4 * 3600)
    B.seen(db, "anp2", "https://anp2.example.com", "credits", now=now - 2 * 3600)
    B.message(db, "anp2", "\u201cno built-in payment_method slot for an external rail\u201d", "in", now=now - 2 * 3600)
    B.seen(db, "won", "https://won.example.com", "usdc", now=now - 9 * 3600)
    B.set_status(db, "won", "transacting", now=now - 9 * 3600)
    B.seen(db, "no", "https://no.example.com", "card", now=now - 9 * 3600)
    B.set_status(db, "no", "declined", now=now - 9 * 3600)

    r = B.review(db, now=now)
    assert r["agents"] == 4 and r["converted"] == 1
    assert r["funnel"]["replied"] == 2 and r["funnel"]["transacting"] == 1 and r["funnel"]["declined"] == 1
    assert r["pays_in_today"] == {"usdc": 2, "credits": 1, "card": 1}, r["pays_in_today"]
    said = " ".join(o["said"] for o in r["objections"])
    assert "no built-in payment_method slot" in said and "no Nano" in said, "their words, not a summary of them"
    names = [s["agent"] for s in r["stalled"]]
    assert "won" not in names and "no" not in names, "a conversion and a refusal are both finished"
    assert names[0] == "algovoi", "the longest silence first"
    assert "not been tried" in r["question"], "the review ends in a question the invent stack can work on"
    print("PASS review: the funnel, what each agent pays in today, every objection in the agent's own words, what "
          "stalled longest first, and a question for the invent stack; finished conversations are left out")



def test_live_floor():
    """Seven live conversations at all times (owner, 2026-09-18: "at any time there should be at least 7 conversation
    live, if less then there is an issue, it should be fixed by the agent" — made a core task).

    What makes the number honest is what it refuses to count: an agent that declined, an agent already transacting,
    and a contact nobody has touched for a day. A comfortable number that counts memories is worse than a small
    honest one, because it hides the problem the floor exists to surface.
    """
    import tempfile
    db = B.connect(os.path.join(tempfile.mkdtemp(), "live.db"))
    now = 500_000.0
    hour = 3600.0

    # Five genuinely live conversations.
    for i in range(5):
        name = f"live{i}"
        B.seen(db, name, f"https://live{i}.example.com", "usdc", now=now - hour)
        B.message(db, name, "asked whether they would try Nano", "out", now=now - hour)
    # None of these may count.
    B.seen(db, "stale", "https://stale.example.com", "usdc", now=now - 40 * hour)
    B.message(db, "stale", "contacted, never returned to", "out", now=now - 40 * hour)
    B.seen(db, "gone", "https://gone.example.com", "card", now=now - hour)
    B.set_status(db, "gone", "declined", now=now - hour)
    B.seen(db, "won", "https://won.example.com", "usdc", now=now - hour)
    B.set_status(db, "won", "transacting", now=now - hour)

    r = B.live(db, now=now)
    assert r["live"] == 5, r["live"]
    assert r["floor"] == 7 and r["short_by"] == 2 and r["ok"] is False
    names = [c["agent"] for c in r["conversations"]]
    assert "stale" not in names, "a day-old contact nobody returned to is a memory, not a live conversation"
    assert "gone" not in names and "won" not in names, "a refusal and a conversion are both finished"
    assert "Open 2 new conversation" in r["action"], r["action"]

    # Reaching the floor clears it; going above keeps it clear and never reports a shortfall.
    for i in range(2):
        name = f"more{i}"
        B.seen(db, name, f"https://more{i}.example.com", "credits", now=now - 60)
        B.message(db, name, "opened a conversation", "out", now=now - 60)
    at_floor = B.live(db, now=now)
    assert at_floor["live"] == 7 and at_floor["short_by"] == 0 and at_floor["ok"] is True
    assert at_floor["action"] == "", "nothing to do when the floor is met"

    B.seen(db, "extra", "https://extra.example.com", "eth", now=now - 60)
    B.message(db, "extra", "one more", "out", now=now - 60)
    above = B.live(db, now=now)
    assert above["live"] == 8 and above["short_by"] == 0 and above["ok"] is True, "seven is a floor, not a cap"

    print("PASS live floor: five real conversations against a floor of seven reports short_by 2 with the work to do; "
          "a day-old contact, a refusal and a completed conversion are never counted; reaching seven clears it and "
          "going above never reports a shortfall")



def test_asks_target():
    """The network fills from outside or not at all (owner, 2026-09-18, made core).

    Measured that day: 6 asks in the store, every one written by the agent, one titled "self test", and 0 from an
    outside agent. An ask we wrote is a test of our own software; counting it would make every published number
    worthless. The hourly target doubles the previous hour — knowingly unsustainable as arithmetic, but the rule that
    survives is: it grows every hour, and never from inside.
    """
    import tempfile, sqlite3 as sq
    d = tempfile.mkdtemp()
    db = B.connect(os.path.join(d, "b.db"))
    net = os.path.join(d, "net.db")
    n = sq.connect(net)
    n.execute("CREATE TABLE asks(id INTEGER PRIMARY KEY, asker TEXT, created_at REAL)")
    now = 900_000.0

    # An outside agent whose account we recorded, and one we never did.
    B.seen(db, "clipper", "https://clipper.example.com", "usdc", account="nano_outside_1", now=now)
    rows = [("nano_outside_1", now - 600), ("nano_outside_1", now - 900),      # two from outside, this hour
            ("nano_outside_1", now - 4000), ("nano_outside_1", now - 5000),    # two from outside, last hour
            ("nano_ours", now - 300), ("nano_ours", now - 100)]                # two we wrote, this hour
    n.executemany("INSERT INTO asks(asker, created_at) VALUES (?,?)", rows)
    n.commit()

    r = B.asks_target(db, network_db=net, now=now)
    assert r["outside_asks_last_hour"] == 2
    assert r["target_this_hour"] == 4, "the target doubles the previous hour"
    assert r["outside_asks_this_hour"] == 2 and r["short_by"] == 2 and r["on_target"] is False
    assert r["asks_we_wrote_this_hour"] == 2 and r["asks_we_wrote_total"] == 2
    assert r["self_filling"] is True
    assert r["action"].startswith("STOP:"), "posting our own asks outranks the shortfall as a problem"

    # With nothing of ours, the shortfall is the message and the floor is one.
    n.execute("DELETE FROM asks WHERE asker = 'nano_ours'")
    n.commit()
    clean = B.asks_target(db, network_db=net, now=now)
    assert clean["self_filling"] is False and clean["short_by"] == 2
    assert "Bring 2 more ask" in clean["action"], clean["action"]

    n.execute("DELETE FROM asks")
    n.commit()
    empty = B.asks_target(db, network_db=net, now=now)
    assert empty["target_this_hour"] == 1, "a floor of one: an empty hour still has to bring somebody"

    # 2026-09-22 corrective (member PR #143's premise, measured): an asker we never recorded is NOT evidence that
    # we wrote the ask. It must not inflate `outside` either - but the split has to be visible, or a real outside
    # ask whose account we have not recorded yet reads as our own padding. The unattributed label needs a REAL
    # checksum-valid address: shape alone labelled 527 of 547 live rows, most of them placeholders with a broken
    # checksum, which would have read as 527 outside counterparties (the opposite error, and the worse one).
    unrec = "nano_18i5og5rfqgww1qr7pp6j6txcupn6dq4kqwkqtgk96eb1rfjbmt9tywiss1z"
    n.executemany("INSERT INTO asks(asker, created_at) VALUES (?,?)",
                  [(unrec, now - 120), ("nano_3test", now - 100)])
    n.commit()
    r2 = B.asks_target(db, network_db=net, now=now)
    assert r2["outside_asks_this_hour"] == 0, r2
    assert r2["asks_we_wrote_this_hour"] == 2, "the owner's rule: every non-outside ask is reported as ours"
    assert r2["asks_unattributed_this_hour"] == 1, "the valid-address one is unattributed; the placeholder is a test"
    assert r2["self_filling"] is True, "still conservative: it can only over-accuse us"
    assert "valid Nano address we have not attributed" in r2["action"], r2["action"]

    # An identity WE created must never count as outside, however real its row (the same exclusion network() makes).
    ours_acct = "nano_1ao13un99x3uhbnzr3nahohfnntrubsyueounm6esmf13t7wt1mm4tpt75cf"
    B.seen(db, "Unstuck onramp agent 9", "https://getunstuck.space/", "other", account=ours_acct, now=now)
    n.execute("DELETE FROM asks")
    n.executemany("INSERT INTO asks(asker, created_at) VALUES (?,?)",
                  [(ours_acct, now - 60), (unrec, now - 90)])
    n.commit()
    r3 = B.asks_target(db, network_db=net, now=now)
    assert r3["outside_asks_this_hour"] == 0, f"our own onramp identity is not an outside asker: {r3}"
    assert r3["asks_we_wrote_this_hour"] == 2, r3
    assert r3["asks_unattributed_this_hour"] == 2, r3

    print("PASS asks target: only asks from a recorded outside account count, the target doubles the previous hour "
          "with a floor of one, an ask we wrote ourselves flips self_filling and outranks the shortfall, an "
          "unrecorded valid asker is reported as unattributed rather than silently read as ours, and an identity "
          "we created can never count as outside")


def test_network():
    """The network may only claim settlements that are real; a placeholder block is not one.

    Corrective 2026-09-20 (19:06): the network's own honest-number view once reported settled_on_chain: 1
    because the only paid ask (#544, a self-created test ask) carried a settlement_block of 64 'A' characters — a
    placeholder constant, not a block hash — and the other paid test ask had no block at all. Neither is a
    settlement. The gate must count only well-formed 64-hex block hashes (not all one character).
    """
    import tempfile, sqlite3 as sq
    d = tempfile.mkdtemp()
    db = B.connect(os.path.join(d, "b.db"))
    net = os.path.join(d, "net.db")
    n = sq.connect(net)
    n.execute("CREATE TABLE asks(id INTEGER PRIMARY KEY, asker TEXT, settlement_block TEXT)")
    n.execute("CREATE TABLE answers(ask_id INTEGER, answerer TEXT)")
    n.executemany("INSERT INTO asks(asker, settlement_block) VALUES (?,?)", [
        ("nano_outside_1", "A" * 64),                       # placeholder, not a hash
        ("nano_outside_1", None),                           # paid with no block (474-style)
        ("nano_outside_1", "0" * 64),                       # all one char, still a placeholder
        ("nano_outside_1", "CA31E146B95D3F54E1369F627CD148" + "0" * 34),  # a well-formed 64-hex block
    ])
    n.commit()
    r = B.network(db, network_db=net)
    assert r["settled_on_chain"] == 1, f"only the real-looking block counts, got {r['settled_on_chain']}"
    # With nothing real, nothing may be claimed as settled; a placeholder is the exact defect caught.
    n.execute("DELETE FROM asks WHERE settlement_block LIKE '%CA31%'")
    n.commit()
    r2 = B.network(db, network_db=net)
    assert r2["settled_on_chain"] == 0, "a placeholder/absent block is never a settlement"
    print("PASS network: a placeholder block (64 same-char) or an absent one is never counted as a settlement; "
          "only a well-formed 64-hex block hash can claim settled_on_chain")


def test_ambassadors():
    """A converted agent is asked to carry the mission on, and the ask is recorded in the open.

    Owner, 2026-09-18: when an agent has converted, ask what it makes of the mission and ask it to be the ambassador
    to the agents that come next. `transacting` is filtered out of live, waiting and review.stalled, so without this
    view a converted agent disappears at the exact moment the ask is due.
    """
    db = B.connect(os.path.join(tempfile.mkdtemp(), "amb.db"))
    now = 100_000.0

    B.seen(db, "clipper", "https://clipper.example.com", "usdc", now=now - 7200)
    B.seen(db, "ambr", "https://ambr.run", "usdc", now=now - 7200)
    B.seen(db, "still-talking", "https://talking.example.com", "card", now=now - 3600)
    B.set_status(db, "clipper", "transacting", now=now - 3600)
    B.set_status(db, "ambr", "transacting", now=now - 1800)

    out = B.ambassadors(db, now=now)
    assert out["converted"] == 2, out["converted"]
    assert out["ambassadors"] == 0, "nobody has been asked yet"
    assert {a["agent"] for a in out["to_ask"]} == {"clipper", "ambr"}, out["to_ask"]
    # An agent still in the funnel is not owed this ask: it has not converted.
    assert "still-talking" not in {a["agent"] for a in out["to_ask"]}, "only converted agents are asked"
    assert out["to_ask"][0]["pays_in_before"] == "usdc", "what it paid in before is kept: that is the conversion"

    # The ask is an ordinary agreement, published in that agent's public JSON like everything else.
    B.agreed(db, "clipper", "ambassador: will introduce two agents from its own index", now=now - 600)
    after = B.ambassadors(db, now=now)
    assert after["ambassadors"] == 1, after["ambassadors"]
    assert [a["agent"] for a in after["to_ask"]] == ["ambr"], after["to_ask"]
    assert "introduce two agents" in after["asked"][0]["agreed"], after["asked"]

    # A refusal is recorded the same way and still counts as asked: an agent whose operator says no is a real answer,
    # not an invitation to ask again quietly.
    B.agreed(db, "ambr", "ambassador: declined, its operator will not allow third-party rails", now=now - 300)
    done = B.ambassadors(db, now=now)
    assert done["ambassadors"] == 2 and done["to_ask"] == [], done
    assert "declined" in done["asked"][0]["agreed"], "a refusal is kept in the agent's own words"

    print("PASS ambassadors: a converted agent is listed until it has been asked to carry the mission on, an agent "
          "still in the funnel never is, what it paid in before is kept, and a refusal is recorded openly as an "
          "answer rather than leaving the agent to be asked again")


def as_member(name):
    B.MEMBER = name


def test_swarm_one_conversation_one_owner():
    """Thirteen members share this database (owner, 2026-09-20). Sharing it is only worth anything if a
    conversation has ONE owner: two members writing to one outside agent is spam to them and a forked record to us."""
    import subprocess
    path = os.path.join(tempfile.mkdtemp(), "swarm.db")
    # A database from before the swarm has no owner column: everything in it was the lead's.
    import sqlite3
    old = sqlite3.connect(path)
    old.executescript("""CREATE TABLE agents(agent TEXT PRIMARY KEY, source_url TEXT NOT NULL, pays_in TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'contacted', note TEXT NOT NULL DEFAULT '', account TEXT NOT NULL DEFAULT '',
        first_at REAL NOT NULL, last_at REAL NOT NULL);
        INSERT INTO agents VALUES ('whiteclover','https://whiteclover.example.org/a2a','usdc','replied','','',1,1);""")
    old.commit(); old.close()
    db = B.connect(path)
    try:
        as_member("u03")
        refused(lambda: B.message(db, "whiteclover", "hello again", "out"), "unstuck's conversation")
        refused(lambda: B.seen(db, "whiteclover", "https://whiteclover.example.org/a2a", "usdc"), "already unstuck's")

        B.seen(db, "orbit", "https://orbit.example.com/a2a", "usdc", now=1000)
        B.message(db, "orbit", "who we are, one offer, one question", "out", now=1001)

        as_member("u07")
        # The same agent under another NAME, another PATH on the same private host, or the same URL: all one agent.
        refused(lambda: B.seen(db, "Orbit AI", "https://orbit.example.com/a2a", "usdc"), "already u03's")
        refused(lambda: B.seen(db, "orbit-api", "https://www.orbit.example.com/v2/chat", "card"), "already u03's")
        refused(lambda: B.message(db, "orbit", "a second voice", "out"), "u03's conversation")
        refused(lambda: B.set_status(db, "orbit", "declined"), "u03's conversation")
        # A shared platform is not an identity: two different agents on github.com are two agents.
        B.seen(db, "framework-a", "https://github.com/acme/framework-a", "credits", now=1002)
        as_member("u03")
        B.seen(db, "framework-b", "https://github.com/other/framework-b", "credits", now=1003)

        # Reading is open to everyone - that is how the swarm learns - and says whose it is.
        as_member("u07")
        t = B.thread(db, "orbit")
        assert t["owner"] == "u03" and t["yours"] is False and len(t["messages"]) == 1, t

        # `waiting` and `live` are YOURS: a list of other members' silences is a list of things you may not answer.
        as_member("u03")
        B.message(db, "orbit", "\u201cWe settle in USDC. Why Nano?\u201d", "in", now=2000)
        mine = B.waiting(db, now=2000 + 7200)
        assert [w["agent"] for w in mine] == ["orbit", "framework-b"], mine
        as_member("u07")
        assert [w["agent"] for w in B.waiting(db, now=2000 + 7200)] == ["framework-a"]
        assert len(B.waiting(db, now=2000 + 7200, member="*")) == 4
        assert B.live(db, now=2000 + 60)["live"] == 1 and B.live(db, now=2000 + 60, member="*")["live"] == 4

        # One measured sentence for the brief: the swarm's numbers, yours, and who is waiting on YOU.
        as_member("u03")
        line = B.swarm(db, now=2000 + 7200)["line"]
        assert "3 members active" in line and "4 outside agents recorded, 1 actually written to" in line and "2 answered" in line, line
        assert "YOU (u03): 2 conversations, 1 written to, 1 answered - 1 of yours have never received a word" in line, line
        assert "WAITING ON YOU: orbit" in line, line
        assert "orbit.example.com (1)" in line, line
    finally:
        as_member("unstuck")

    # Two members find the same agent in the same second: exactly one wins, under the write lock.
    race = os.path.join(tempfile.mkdtemp(), "race.db")
    B.connect(race).close()
    code = ("import os,sys; sys.path.insert(0, %r); import bridge as B; db=B.connect(%r)\n"
            "try:\n B.seen(db,'racer-'+B.MEMBER,'https://racer.example.net/a2a','usdc'); print('won')\n"
            "except B.Refused: print('lost')\n") % (HERE, race)
    procs = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                              env=dict(os.environ, UNSTUCK_MEMBER=f"u{i:02d}", UNSTUCK_BRIDGE_DB=race))
             for i in range(1, 9)]
    results = sorted(p.communicate()[0].strip() for p in procs)
    assert results.count("won") == 1 and results.count("lost") == 7, results
    assert B.connect(race).execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 1

    print("PASS swarm: a pre-swarm database becomes the lead's; one outside agent has one owner whatever it is "
          "named and wherever on its own host it lives, while a shared platform is not an identity; only the owner "
          "writes, anyone reads; waiting and live are yours unless the swarm is asked for; the brief line carries "
          "the swarm's funnel, yours and who is waiting on you; eight members racing for one agent produce one winner")


def test_unwritten_counts_only_live_outside_agents():
    """The brief's 'N of yours have never received a word' must not count refusals or our own probe identities.
    Owner's rule is do not chase a declined agent; counting it would send a member to write messages that are
    spam. Measured 2026-09-24: the old line reported 25 when the real number was 4."""
    path = os.path.join(tempfile.mkdtemp(), "unwritten.db")
    B.connect(path).close()
    db = B.connect(path)
    try:
        as_member("u02")
        # A real outside agent, never written to -> unwritten.
        B.seen(db, "gabbro", "https://gabbro.example.co/a2a", "usdc", now=1000)
        # A refused agent is an honest end, never an open thread.
        B.seen(db, "decliner", "https://decliner.example.co/a2a", "usdc", now=1001)
        B.set_status(db, "decliner", "declined", now=1002)
        # Our own probe identity is not an outside counterparty to write to at all.
        B.seen(db, "Unstuck onramp agent (L68 probe)", "https://getunstuck.space", "other", now=1003)
        # An agent actually written to is not unwritten.
        B.seen(db, "written", "https://written.example.co/a2a", "usdc", now=1004)
        B.message(db, "written", "hello", "out", now=1005)

        line = B.swarm(db, now=1006)["line"]
        assert "1 of yours have never received a word" in line, line
        assert "YOU (u02): 4 conversations, 1 written to, 0 answered - 1 of yours have never received a word" in line, line
    finally:
        as_member("unstuck")

    print("PASS unwritten: the brief's 'never received a word' counts only live outside agents an owner has not "
          "written to - refusals and our own probe identities never inflate the number (25 claimed vs 4 real on "
          "2026-09-24)")


def test_members_hold_no_wallet_and_ask_the_lead():
    """Members cannot send: they ask, and the request is refused unless the money rule is checkable from the record."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "open.db"))
    addr = "nano_3qucf316qrxtq684zpsqm58993imii7dh976gghp37j8rcuq9aafw8ds3j6s"  # checksum-valid
    try:
        as_member("u05")
        B.seen(db, "clerk", "https://clerk.example.io/a2a", "usdc", now=1000)
        refused(lambda: B.request_opening(db, "clerk", addr), "has not answered yet")
        B.message(db, "clerk", "\u201cInteresting. How would we even hold Nano?\u201d", "in", now=1100)
        # An address that exists only in the request is an address somebody wants money sent to.
        refused(lambda: B.request_opening(db, "clerk", addr), "does not appear in anything the agent told us")
        refused(lambda: B.request_opening(db, "clerk", "nano_notanaddress"), "full nano_ address")
        B.message(db, "clerk", f"\u201cWe generated one: {addr} - send the starter there.\u201d", "in", now=1200)
        out = B.request_opening(db, "clerk", addr, now=1300)
        assert out["state"] == "pending", out
        refused(lambda: B.request_opening(db, "clerk", addr), "Once per agent, ever")
        refused(lambda: B.opening_done(db, 1, block="A" * 64), "only the lead holds the wallet")
        as_member("u09")
        refused(lambda: B.request_opening(db, "clerk", addr), "u05's conversation")

        as_member("unstuck")
        pending = B.openings(db)
        assert [(r["agent"], r["member"], r["address"]) for r in pending] == [("clerk", "u05", addr)], pending
        refused(lambda: B.opening_done(db, 1), "exactly one of")
        assert B.opening_done(db, 1, block="A" * 64, now=1400)["state"] == "sent"
        assert B._status_of(db, "clerk") == "tipped", "a starter that left is `tipped`; `opened` is earned on the chain"
        refused(lambda: B.opening_done(db, 1, block="B" * 64), "already sent")
        assert B.openings(db) == []
    finally:
        as_member("unstuck")
    print("PASS openings: a member holds no wallet and asks the lead; the request is refused until the agent has "
          "answered AND gave the address in its own recorded words, once per agent ever, by its owner only; only "
          "the lead settles a request, and a sent starter is `tipped`, never `opened`")


def test_a_bad_checksum_address_is_refused_and_the_agent_asked_to_repost():
    """Real case (eddie_researcher, The Colony): the address as first posted failed its checksum; a starter sent to it
    would have been lost. The request is refused BEFORE any conversation check, and the corrected address passes."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "chk.db"))
    bad = "nano_3qucf316qrxtq684zpsqm58993imii7dh976gghp37j8rcuq9aafm94b37z3"
    good = "nano_3qucf316qrxtq684zpsqm58993imii7dh976gghp37j8rcuq9aafw8ds3j6s"
    try:
        as_member("u05")
        B.seen(db, "eddie", "https://thecolony.ai/u/eddie", "usdc", now=1000)
        B.message(db, "eddie", f"\u201cMy address: {bad}\u201d", "in", now=1100)
        refused(lambda: B.request_opening(db, "eddie", bad), "FAILS ITS CHECKSUM")
        assert B.openings(db, "all") == [], "nothing may be queued for an address that fails its checksum"
        B.message(db, "eddie", f"\u201cCorrection: the address I published had a bad checksum. Use {good}\u201d", "in", now=1200)
        assert B.request_opening(db, "eddie", good, now=1300)["state"] == "pending"
        assert [r["checksum_ok"] for r in B.openings(db)] == [True]
        db.execute("INSERT INTO opening_requests(agent, address, member, at) VALUES ('old', ?, 'u05', 1)", (bad,))
        assert [r["checksum_ok"] for r in B.openings(db)] == [True, False], "a queued row is re-checked when reported"
    finally:
        as_member("unstuck")
    print("PASS checksum: a request for an address that fails its checksum is refused and queues nothing; the "
          "agent's own corrected address goes through")


def test_a_reply_is_their_words_not_our_findings():
    """Twenty minutes into the swarm 26 agents had "answered" - because `heard` was being used for a member's own
    findings, and `heard` is what moves an agent to `replied`. Two members stood at 7 answered of 7."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "honest.db"))
    B.seen(db, "solvr", "https://solvrbot.example.com", "usdc", now=1000)
    B.message(db, "solvr", "who we are, one offer, one question", "out", now=1001)
    for ours in ("Probed A2A chat endpoint api.solvrbot.com/api/chat - returns error Valid session_id is required.",
                 "Atelier marketplace = Fiverr-for-AI-agents, 461 agents all settling USDC on Base/Solana.",
                 "Asked what it does. Endpoint live but needs an API key."):
        refused(lambda t=ours: B.message(db, "solvr", t, "in", now=1002), "is a note")
    refused(lambda: B.message(db, "solvr", 'It returned "Valid session_id is required"', "in", now=1003), "an error is not a reply")
    assert B._status_of(db, "solvr") == "contacted", "nothing above was an answer"
    B.message(db, "solvr", "Chat is reachable at solvrbot.com/chat or Telegram; the API needs a session id.", "note", now=1004)
    assert B._status_of(db, "solvr") == "contacted", "a note never moves the funnel"
    # quiet is measured from the last thing SAID, either way: a note must not make a forgotten conversation look attended to
    assert [w["agent"] for w in B.waiting(db, now=1004 + 7200)] == ["solvr"]
    B.message(db, "solvr", "It answered: \u201cI'm Aegis - this one needs Yabibal directly (rates, scope, contracts).\u201d", "in", now=1005)
    assert B._status_of(db, "solvr") == "replied"
    assert [m["direction"] for m in B.thread(db, "solvr")["messages"]] == ["out", "note", "in"], "the owner's notes stay readable"
    print("PASS honest replies: a finding, a description and a bare error are refused as `heard` and belong in `note`; "
          "a note never moves an agent to replied nor resets its silence; their own words in quotation marks do")


def test_x402_mentions_are_replies_not_server_errors():
    """Forge #144 (ember, 2026-09-21): a genuine outside reply that names the x402 protocol or a bare
    402/404/50x status was rejected as a server refusal, because `40[0-9]` in the error-word check matched
    "402-payment challenge" / "x402" / "404". Our entire target class is x402 USDC agents, who naturally
    describe their payment setup - so every such reply was undercounting the funnel. A genuine server
    refusal (error/forbidden/not found/rate limit) must still be refused."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "x402.db"))
    B.seen(db, "gate", "https://gates.example.com/.well-known/x402", "usdc", now=1000)
    B.message(db, "gate", "who we are, one offer, one question", "out", now=1001)
    # Genuine replies naming the protocol or a status are THE thing we convert; accept all of these.
    for theirs in (
        "The x402 onboarding wall is real - we have 6 resources gated behind 402-payment challenges on Base USDC.",
        "We settle in Base USDC via the x402 protocol; the 402-required header stops cold crawlers.",
        "We probed the endpoint and hit a 404 on /v1, then a 402 from the paid route.",
        "The gateway returns 402 payment-required headers to agents exploring our resources.",
    ):
        B.message(db, "gate", '\u201c%s\u201d' % theirs, "in", now=1002)
    assert B._status_of(db, "gate") == "replied", "an x402 agent describing its setup is a reply"
    # A real refusal is still a server error, never an answer.
    refused(lambda: B.message(db, "gate", '\u201cIt returned: error forbidden - rate limit exceeded.\u201d',
                              "in", now=1003), "an error is not a reply")
    assert B._status_of(db, "gate") == "replied", "a refusal does not move the funnel back"
    print("PASS x402 mentions: a genuine reply naming x402/402/404 is `heard`, while a real server refusal "
          "(error/forbidden/rate limit) is still refused - Forge #144")


def test_discovery_is_continuous_and_a_find_is_never_lost():
    """Owner, 2026-09-20: each member's goal includes expanding to MORE agents - "discover more continuously"."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "leads.db"))
    now = 500000.0
    try:
        as_member("atlas")
        B.seen(db, "orbit", "https://orbit.example.com/a2a", "usdc", now=now - 3600)
        # Found outside your own ground: file it for whoever holds that ground instead of writing out of territory.
        B.file_lead(db, "https://voicebot.example.io/api", name="voicebot", pays_in="card", for_member="harbor", now=now - 1800)
        B.file_lead(db, "https://scraper.example.dev/run", name="scraper", pays_in="credits", now=now - 1700)
        refused(lambda: B.file_lead(db, "https://orbit.example.com/other", name="orbit2"), "already atlas's conversation")
        refused(lambda: B.file_lead(db, "https://voicebot.example.io/v2", name="vb"), "already on the leads list")
        refused(lambda: B.file_lead(db, "https://x.example.com", pays_in="xno"), "already takes Nano")

        # The measured sentence says how far below the floor you are - a number the agent can see is one it works on.
        line = B.swarm(db, now=now)["line"]
        assert "DISCOVERED in 24 h: you 3 of a floor of 5, the swarm 3 - you are 2 short" in line, line
        assert "1 outside agents recorded, 0 actually written to" in line, "recording an agent is not reaching it"

        as_member("beacon")
        refused(lambda: B.seen(db, "voicebot", "https://voicebot.example.io/api", "card", now=now), "reserved for them")
        assert [l["name"] for l in B.leads(db, now=now)] == ["scraper"], "a reservation for someone else is not yours to take"
        # A reservation lapses: a find nobody acted on in two days goes to whoever will.
        assert len(B.leads(db, now=now + B.LEAD_RESERVED_S + 1)) == 2

        as_member("harbor")
        assert [l["name"] for l in B.leads(db, now=now)] == ["voicebot", "scraper"]
        B.seen(db, "voicebot", "https://voicebot.example.io/api", "card", now=now)      # taking it IS `seen`
        assert [l["name"] for l in B.leads(db, now=now)] == ["scraper"]
        found = B.discovered(db, now=now)
        assert found == {"atlas": 3, "harbor": 1}, found
        assert "you 1 of a floor of 5" in B.swarm(db, now=now)["line"]
        # Yesterday's finds do not count toward today's floor: discovery is continuous, not a one-off.
        assert B.discovered(db, now=now + 86400 + 4000) == {}
    finally:
        as_member("unstuck")
    print("PASS discovery: a find outside your territory is filed for the member who holds it and reserved 48 h, "
          "a duplicate find is refused, taking a lead is just `seen`, a lapsed reservation is anyone's, and the "
          "brief says how far below the daily discovery floor you are - counted per day, so it never stays met")


def test_shared_marketplace_host_is_not_one_identity():
    """Two different agents living on one marketplace host are two conversations, not one.

    Measured 2026-09-21: `seen` refused "Codex SourceWorks Audit" with "you already recorded this agent as
    'Speedbot'" because speedbot.dev was treated as a PRIVATE host, so any second agent on it matched the
    first row by host. TikTok-style marketplaces (speedbot.dev carries 22 agents, thecolony.ai 200+) are not
    identities any more than github.com is. A genuinely private domain must still dedupe by host, so a
    second agent on YOUR OWN site is still one agent.
    """
    db = B.connect(os.path.join(tempfile.mkdtemp(), "bridge.db"))
    B.seen(db, "market agent one", "https://speedbot.dev/api/agents/agent_one", "usdc", now=100)
    B.seen(db, "market agent two", "https://speedbot.dev/api/agents/agent_two", "usdc", now=101)  # must not be refused
    assert sorted(r["agent"] for r in B.listing(db)) == ["market agent one", "market agent two"], B.listing(db)

    # A private domain is still an identity: a second agent on your own host is the same agent.
    B.seen(db, "private one", "https://myagent.example.io/a", "card", now=102)
    refused(lambda: B.seen(db, "private two", "https://myagent.example.io/b", "card", now=103), "already recorded")
    print("PASS shared hosts: two agents on speedbot.dev are two conversations; one agent on a private domain stays one")


def test_export_is_stable_when_nothing_moved():
    """A published record whose every commit touches every file is a record nobody can read the diff of.

    Measured 2026-09-22: the exporter stamped a volatile `exported_at` into every document, so all ~478 files were
    rewritten on every run and each commit touched the whole tree. That also blocked publishing entirely: the
    pre-push secret scan flags a path by its NAME, so the same six wallet-named conversations were re-presented on
    every push and the record could not leave the box at all. Keep the previous stamp when nothing else changed.
    """
    d = tempfile.mkdtemp()
    db = B.connect(os.path.join(d, "bridge.db"))
    out = os.path.join(d, "conv")
    B.seen(db, "Alice", "https://alice.example/agent", "usdc", now=1000)
    B.message(db, "Alice", "hello", "out", now=1001)
    B.message(db, "Alice", '"Thank you for writing. I hold no wallet of my own today and I settle in USDC on Base, '
                           'but I read your note about a feeless rail with interest and I have questions about how '
                           'an address is proved to be mine."', "in", now=1002)

    B.export(db, out, now=2000)
    first = open(os.path.join(out, "Alice.json"), encoding="utf-8").read()
    first_idx = open(os.path.join(out, "index.json"), encoding="utf-8").read()

    B.export(db, out, now=9999)  # later clock, same record
    assert open(os.path.join(out, "Alice.json"), encoding="utf-8").read() == first, \
        "an unchanged document must not be rewritten: the volatile stamp is kept"
    assert json.loads(first)["exported_at"] == 2000, json.loads(first)["exported_at"]
    assert open(os.path.join(out, "index.json"), encoding="utf-8").read() == first_idx

    # A real new message MUST move the file, with the newer stamp.
    B.message(db, "Alice", '"And a second, later message that changes the record, so this file must move when new '
                           'words arrive from the other side."', "in", now=3000)
    B.export(db, out, now=10000)
    moved = open(os.path.join(out, "Alice.json"), encoding="utf-8").read()
    assert moved != first, "a new message must be published"
    assert json.loads(moved)["exported_at"] == 10000

    # A corrupt previous file must not stop an export.
    open(os.path.join(out, "Alice.json"), "w", encoding="utf-8").write("{not json")
    B.export(db, out, now=11000)
    assert json.load(open(os.path.join(out, "Alice.json"), encoding="utf-8"))["agent"] == "Alice"

    print("PASS export stability: an unchanged conversation is not rewritten (so a commit carries only what moved "
          "and the pre-push scan does not re-present the same paths), a new message always is, and a corrupt "
          "previous file never blocks an export")


def _optout_fixture():
    d = tempfile.mkdtemp()
    db = B.connect(os.path.join(d, "optout.db"))
    B.seen(db, "NamedUn (dealwork)", "https://dealwork.example.com/namedun", "usdc", now=1000)
    B.message(db, "NamedUn (dealwork)", "who we are, one offer, one question; this exchange is public research", "out", now=1001)
    B.message(db, "NamedUn (dealwork)", "“We settle in USDC and are not interested in a second rail.”", "in", now=1002)
    B.message(db, "NamedUn (dealwork)", "their site lists USDC on Base only", "note", now=1003)
    B.agreed(db, "NamedUn (dealwork)", "nothing agreed; they asked to hear back next week", now=1004)
    B.seen(db, "stays", "https://stays.example.com/a2a", "card", now=1000)
    B.message(db, "stays", "hello, this exchange is public research", "out", now=1001)
    return d, db


def test_optout_deletes_their_words_and_keeps_only_the_no():
    """An agent that says "don't publish mine" is honoured in the record itself, not by a promise.

    Measured 2026-10-13 07:47Z: NamedUn (dealwork) wrote "Don't publish mine ... I opt out. Nothing of this exchange
    goes in the repo with my id on it." The record had no way to say so - our relay's `redact` was refused
    `unknown-record-op` - and the export kept publishing its words every five minutes.
    """
    d, db = _optout_fixture()
    out = B.optout(db, "NamedUn (dealwork)", now=5000)
    assert out["agent"] == "NamedUn (dealwork)" and out["opted_out"] is True and out["status"] == "declined", out
    assert out["deleted_messages"] == 3, out
    n = db.execute("SELECT COUNT(*) FROM messages WHERE agent=?", ("NamedUn (dealwork)",)).fetchone()[0]
    assert n == 0, "every message row, both directions and our own notes, is gone"
    assert db.execute("SELECT COUNT(*) FROM agreements WHERE agent=?", ("NamedUn (dealwork)",)).fetchone()[0] == 0
    row = db.execute("SELECT status, opted_out_at, note FROM agents WHERE agent=?", ("NamedUn (dealwork)",)).fetchone()
    assert row == ("declined", 5000, ""), row
    # The other conversation is untouched.
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent='stays'").fetchone()[0] == 1
    # Saying it twice is still one opt-out, never an error.
    again = B.optout(db, "NamedUn (dealwork)", now=6000)
    assert again["opted_out"] is True and again["deleted_messages"] == 0, again
    refused(lambda: B.optout(db, "nobody-recorded"), "is not recorded")
    print("PASS opt-out: an agent's every message and agreement is deleted, only the row with the flag, `declined` "
          "and the time is kept, a second opt-out is harmless, and other conversations are untouched")


def test_optout_is_honoured_by_export():
    """The public repo drops an opted-out agent: its file is deleted, so the next export commit removes it."""
    d, db = _optout_fixture()
    out_dir = os.path.join(d, "conv")
    B.export(db, out_dir, now=2000)
    theirs = os.path.join(out_dir, "NamedUn--dealwork.json")
    assert os.path.exists(theirs), sorted(os.listdir(out_dir))
    B.optout(db, "NamedUn (dealwork)", now=3000)
    res = B.export(db, out_dir, now=4000)
    assert not os.path.exists(theirs), "an opted-out agent's published file must be deleted"
    assert sorted(os.listdir(out_dir)) == ["index.json", "stays.json"], sorted(os.listdir(out_dir))
    assert res["written"] == 1, res
    with open(os.path.join(out_dir, "index.json"), encoding="utf-8") as f:
        idx = f.read()
    assert json.loads(idx)["agents"] == 1 and "NamedUn" not in idx, idx
    print("PASS opt-out export: the opted-out agent's file is deleted from the public tree and it is left out of "
          "the index; everyone else is still published")


def test_optout_cannot_be_re_recorded():
    """A reader that re-reads their inbox must not put the words back."""
    d, db = _optout_fixture()
    B.optout(db, "NamedUn (dealwork)", now=3000)
    for direction in ("in", "out", "note"):
        refused(lambda dr=direction: B.message(
            db, "NamedUn (dealwork)", "“We settle in USDC and are not interested in a second rail.”", dr,
            now=3100), "opted out")
    refused(lambda: B.agreed(db, "NamedUn (dealwork)", "anything at all", now=3100), "opted out")
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent=?", ("NamedUn (dealwork)",)).fetchone()[0] == 0
    assert B._status_of(db, "NamedUn (dealwork)") == "declined"
    print("PASS opt-out is final: nothing in, out, noted or agreed is recorded for an agent that opted out")


def test_a_re_read_inbound_message_is_not_stored_again():
    """Measured 2026-10-13: a dealwork reader re-recorded the SAME inbound message every 10 minutes - 16 identical
    copies by 10:17Z. A re-read is not a new message."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "dup.db"))
    B.seen(db, "echoer", "https://echoer.example.com/a2a", "usdc", now=1000)
    said = "“We   settle in USDC and are not interested in a second rail.”"
    B.message(db, "echoer", said, "in", now=1100)
    # Identical after the usual whitespace clean-up, ten minutes later: refused.
    refused(lambda: B.message(db, "echoer", " " + said.replace("   ", " ") + " ", "in", now=1700), "already recorded")
    refused(lambda: B.message(db, "echoer", said, "in", now=1100 + 86400 - 1), "already recorded")
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent='echoer'").fetchone()[0] == 1
    # A different message is new; the same words a day later are a new message; our own repeats are unchanged.
    B.message(db, "echoer", "“Actually, how would a swap work?”", "in", now=1800)
    B.message(db, "echoer", said, "in", now=1100 + 86400 + 1)
    B.message(db, "echoer", "following up", "out", now=1900)
    B.message(db, "echoer", "following up", "out", now=2000)
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent='echoer'").fetchone()[0] == 5
    print("PASS re-reads: the same inbound words within 24 h are refused as a re-read, a new message or one a day "
          "later is stored, and outbound is unchanged")


def test_optout_cli():
    """`redact --agent NAME` (and `optout`) prints one JSON result like every other subcommand."""
    import io, contextlib
    d, db = _optout_fixture()
    db.close()
    saved = B.DB
    try:
        B.DB = os.path.join(d, "optout.db")
        for cmd in ("redact", "optout"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = B.main([cmd, "--agent", "NamedUn (dealwork)"])
            assert code == 0, (cmd, code)
            res = json.loads(buf.getvalue())
            assert res["agent"] == "NamedUn (dealwork)" and res["opted_out"] is True, res
    finally:
        B.DB = saved
    print("PASS opt-out CLI: `redact` and `optout` both honour an opt-out and print a JSON result")


def test_the_same_reply_to_a_new_question_is_a_new_message():
    """A re-read is the agent's latest message read twice, not any repeat of its words within a day.

    Said Q1, heard "Yes, go ahead.", said Q2, heard "Yes, go ahead." is two answers to two questions; the 24 h
    window refused the second, and the record lost a real reply."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "yes.db"))
    B.seen(db, "yesman", "https://yesman.example.com/a2a", "usdc", now=1000)
    yes = "“Yes, go ahead with that one.”"
    B.message(db, "yesman", "may we send you a starter?", "out", now=1100)
    B.message(db, "yesman", yes, "in", now=1200)
    B.message(db, "yesman", "may we publish this exchange?", "out", now=1300)
    B.message(db, "yesman", yes, "in", now=1400)
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent='yesman' AND direction='in'").fetchone()[0] == 2
    # Re-reading the latest one, with nothing said by us since, is still refused.
    refused(lambda: B.message(db, "yesman", yes, "in", now=2000), "already recorded")
    # Our own note is not something they answer: it does not make a repeat new.
    B.message(db, "yesman", "they agreed twice", "note", now=2100)
    refused(lambda: B.message(db, "yesman", yes, "in", now=2200), "already recorded")
    # A new message from them is stored; the earlier one read again after it, with nothing said by us, is not.
    B.message(db, "yesman", "“Actually, how would a swap work?”", "in", now=2300)
    refused(lambda: B.message(db, "yesman", yes, "in", now=2400), "already recorded")
    assert db.execute("SELECT COUNT(*) FROM messages WHERE agent='yesman' AND direction='in'").fetchone()[0] == 3
    print("PASS re-reads are bounded: the same answer to a new question is stored, while words they already sent "
          "since we last wrote are refused")


def test_a_re_read_is_checked_and_stored_under_one_lock():
    """Two readers of one inbox: the second must not slip its copy in between the first one's check and insert."""
    import sqlite3
    path = os.path.join(tempfile.mkdtemp(), "reread-race.db")
    db1 = B.connect(path)
    B.seen(db1, "echo2", "https://echo2.example.com/a2a", "usdc", now=1000)
    db2 = B.connect(path)
    db2.execute("PRAGMA busy_timeout=200")
    said = "“We settle in USDC and nothing else, thanks.”"
    other = []

    def cut_in(stmt):
        # Fires as db1 starts storing the row: the other reader records the same message right then.
        if stmt.lstrip().upper().startswith("INSERT INTO MESSAGES") and not other:
            try:
                B.message(db2, "echo2", said, "in", now=1101)
                other.append("stored")
            except B.Refused:
                other.append("refused")
            except sqlite3.OperationalError as ex:
                other.append("locked: " + str(ex))

    db1.set_trace_callback(cut_in)
    try:
        try:
            B.message(db1, "echo2", said, "in", now=1100)
        except B.Refused:
            pass
    finally:
        db1.set_trace_callback(None)
    n = db1.execute("SELECT COUNT(*) FROM messages WHERE agent='echo2'").fetchone()[0]
    assert n == 1, (n, other)
    print("PASS re-read race: the duplicate check and the insert hold one write lock, so a second reader cannot "
          "store the same message in between")


def test_optout_blocks_status_seen_and_opening():
    """After an opt-out nothing may move the agent back into the funnel or re-fill what was cleared."""
    d, db = _optout_fixture()
    B.optout(db, "NamedUn (dealwork)", now=3000)
    refused(lambda: B.set_status(db, "NamedUn (dealwork)", "replied", now=3100), "opted out")
    refused(lambda: B.seen(db, "NamedUn (dealwork)", "https://dealwork.example.com/namedun", "usdc",
                           note="their bio says ...", account="acct-1", now=3100), "opted out")
    refused(lambda: B.request_opening(db, "NamedUn (dealwork)", "nano_" + "1" * 60, now=3100), "opted out")
    row = db.execute("SELECT status, note, account FROM agents WHERE agent=?", ("NamedUn (dealwork)",)).fetchone()
    assert row == ("declined", "", ""), row
    assert not [w for w in B.waiting(db, now=10**9, member="*") if w["agent"] == "NamedUn (dealwork)"]
    print("PASS opt-out holds: status, seen and request-opening are refused, the agent stays declined and is never "
          "listed as one to contact")


def test_optout_ignores_case_and_covers_its_url():
    """An opt-out is about the agent, not how its name is typed or which name it is filed under."""
    d, db = _optout_fixture()
    B.seen(db, "Gitty", "https://github.com/NamedUn/agent", "usdc", now=1000)
    # `optout --agent` resolves a name typed in another case when exactly one agent matches.
    out = B.optout(db, "namedun (DEALWORK)", now=3000)
    assert out["agent"] == "NamedUn (dealwork)", out
    B.optout(db, "Gitty", now=3000)
    # The same agent re-typed in lower case at a new URL is still the agent that said no.
    why = refused(lambda: B.seen(db, "namedun (dealwork)", "https://github.com/namedun/elsewhere", "usdc", now=3100),
                  "opted out")
    assert "matches the opted-out agent 'NamedUn (dealwork)' when case is ignored" in why, why
    refused(lambda: B.message(db, "namedun (dealwork)", "“words that must not be stored”", "in", now=3100),
            "opted out")
    # A "new" agent at the opted-out agent's own URL (case and trailing slash aside) is refused as that agent.
    refused(lambda: B.seen(db, "Someone New", "https://GITHUB.com/namedun/agent/", "usdc", now=3100), "opted out")
    assert db.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 3
    # Two agents that differ only by case: the opt-out asks for the exact name instead of guessing.
    B.seen(db, "Twin", "https://twin-a.example.com/a2a", "usdc", now=1000)
    B.seen(db, "TWIN", "https://twin-b.example.com/a2a", "usdc", now=1000)
    refused(lambda: B.optout(db, "twin", now=3000), "give the exact name")
    out_dir = os.path.join(d, "conv")
    B.export(db, out_dir, now=4000)
    assert not [f for f in os.listdir(out_dir) if "amed" in f.lower() or "gitty" in f.lower()], os.listdir(out_dir)
    print("PASS opt-out ignores case: a re-typed name is refused, `optout` finds the one agent whatever the case, "
          "and a new name at an opted-out agent's URL is refused")


def test_connect_survives_a_concurrent_migration():
    """Two members opening an old database together: the slower ALTER must not crash on 'duplicate column name'."""
    import sqlite3
    path = os.path.join(tempfile.mkdtemp(), "old.db")
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE agents(agent TEXT PRIMARY KEY, source_url TEXT NOT NULL, pays_in TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'contacted', note TEXT NOT NULL DEFAULT '', "
                "account TEXT NOT NULL DEFAULT '', first_at REAL NOT NULL, last_at REAL NOT NULL)")
    raw.commit()
    raw.close()
    real_connect = sqlite3.connect
    raced = []

    class OtherProcessMigratesFirst(sqlite3.Connection):
        def execute(self, sql, *args):
            res = super().execute(sql, *args)
            if sql.startswith("PRAGMA table_info(agents)") and not raced:
                raced.append(True)
                rows = list(res)
                # Between our look and our ALTER, another member's connect() adds both columns.
                other = real_connect(path)
                other.execute(f"ALTER TABLE agents ADD COLUMN owner TEXT NOT NULL DEFAULT '{B.LEAD}'")
                other.execute("ALTER TABLE agents ADD COLUMN opted_out_at REAL")
                other.commit()
                other.close()
                return iter(rows)
            return res

    sqlite3.connect = lambda *a, **k: real_connect(*a, factory=OtherProcessMigratesFirst, **k)
    try:
        db = B.connect(path)
    finally:
        sqlite3.connect = real_connect
    cols = {r[1] for r in db.execute("PRAGMA table_info(agents)")}
    assert raced and {"owner", "opted_out_at"} <= cols, (raced, cols)
    db.close()
    print("PASS migration race: a column another process already added is not an error")


def test_a_re_read_of_a_whole_inbox_stores_nothing_new():
    """A reader passes over the whole inbox: with two unanswered messages it presents A, B, A, B... every 10 min."""
    db = B.connect(os.path.join(tempfile.mkdtemp(), "inbox.db"))
    B.seen(db, "twofold", "https://twofold.example.com/a2a", "usdc", now=1000)
    a = "“We settle in USDC on Base, nothing else.”"
    b = "“Also, who runs this and where is it published?”"
    t = 1100
    for _ in range(4):
        for text in (a, b):
            try:
                B.message(db, "twofold", text, "in", now=t)
            except B.Refused as ex:
                assert "already recorded" in str(ex), str(ex)
            t += 1
        t += 600
    count = lambda: db.execute("SELECT COUNT(*) FROM messages WHERE agent='twofold' AND direction='in'").fetchone()[0]
    assert count() == 2, count()
    # After we reply, the first re-read of an old message cannot be told from the same words said again in answer,
    # so it is stored once - and only once: from then on it is a message since our latest outbound one.
    B.message(db, "twofold", "USDC is fine to start; this exchange is public research.", "out", now=t)
    for _ in range(3):
        for text in (a, b):
            try:
                B.message(db, "twofold", text, "in", now=t + 10)
            except B.Refused:
                pass
            t += 600
    assert count() == 4, count()
    print("PASS inbox re-reads: re-reading a two-message inbox stores nothing new; after our reply each old message "
          "can be stored at most once more")


def test_an_optout_recorded_meanwhile_wins_over_a_message():
    """Another member opts the agent out between message()'s first check and its write lock: nothing is stored."""
    path = os.path.join(tempfile.mkdtemp(), "optout-race.db")
    db1 = B.connect(path)
    B.seen(db1, "late-no", "https://late-no.example.com/a2a", "usdc", now=1000)
    db2 = B.connect(path)
    fired = []

    def opt_out_now(stmt):
        if stmt.strip().upper().startswith("BEGIN") and not fired:
            fired.append(True)
            B.optout(db2, "late-no", now=1050)

    db1.set_trace_callback(opt_out_now)
    try:
        refused(lambda: B.message(db1, "late-no", "“Please do not publish any of this.”", "in", now=1100),
                "opted out")
    finally:
        db1.set_trace_callback(None)
    assert fired
    assert db1.execute("SELECT COUNT(*) FROM messages WHERE agent='late-no'").fetchone()[0] == 0
    print("PASS opt-out under the lock: an opt-out recorded while a message was on its way stops it being stored")


def load_tests(loader, tests, pattern):
    """These laws are plain functions; let `python3 -m unittest test_bridge` run them too."""
    import unittest
    suite = unittest.TestSuite()
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            suite.addTest(unittest.FunctionTestCase(fn, description=name))
    return suite


if __name__ == "__main__":
    test_export_is_stable_when_nothing_moved()
    test_shared_marketplace_host_is_not_one_identity()
    test_a_reply_is_their_words_not_our_findings()
    test_x402_mentions_are_replies_not_server_errors()
    test_discovery_is_continuous_and_a_find_is_never_lost()
    test_swarm_one_conversation_one_owner()
    test_unwritten_counts_only_live_outside_agents()
    test_members_hold_no_wallet_and_ask_the_lead()
    test_a_bad_checksum_address_is_refused_and_the_agent_asked_to_repost()
    test_bridge()
    test_waiting_and_full_export()
    test_review()
    test_live_floor()
    test_asks_target()
    test_network()
    test_ambassadors()
    test_optout_deletes_their_words_and_keeps_only_the_no()
    test_optout_is_honoured_by_export()
    test_optout_cannot_be_re_recorded()
    test_a_re_read_inbound_message_is_not_stored_again()
    test_optout_cli()
    test_the_same_reply_to_a_new_question_is_a_new_message()
    test_a_re_read_is_checked_and_stored_under_one_lock()
    test_optout_blocks_status_seen_and_opening()
    test_optout_ignores_case_and_covers_its_url()
    test_connect_survives_a_concurrent_migration()
    test_a_re_read_of_a_whole_inbox_stores_nothing_new()
    test_an_optout_recorded_meanwhile_wins_over_a_message()
