"""Chunk 6: Morpho Blue borrows (R19) and USDC and USDT issuance (R12), on a fake chain that crosses the end of
January 2024. The fake contracts answer from the full list of events, so a log the endpoint fails to return
shows up as a difference from the contract."""

import dataclasses
import datetime as dt
import json

from eth_abi import encode

from ch1runs.abi import parse_event, selector
from ch1runs.morpho import DECLARATIONS as MORPHO_EVENTS
from ch1runs.morpho import R19, R19_MARKETS, R19_READS, build_morpho, deploy_block, morpho_months, sample_pairs
from ch1runs.qa_sources import qa_issuance, qa_morpho
from ch1runs.stablecoins import DECLARATIONS as TOKEN_EVENTS
from ch1runs.stablecoins import R12_SUPPLY, R12_TOTAL, build_issuance, issuance_months
from ch1runs.timeindex import HourIndex, build_hour_blocks
from ch1runs.util import to_unix

from conftest import FakeChain, FakeClient, raw_log, utc, word

# Topic hashes of these events as indexed by block explorers.
PUBLISHED = {
    "Mint": "0xab8530f87dc9b59234c4623bf917212bb2536d647574c8e7e5da92c2ede0c9f8",
    "Burn": "0xcc16f5dbb4873280815c1ee09dbd06736cffcc184412cf7a71a0fdb75d397ca5",
    "Issue": "0xcb8241adb0c3fdb35b70c24ce35c5eb0c17af7431c99f827d44a445ca624176a",
    "Redeem": "0x702d5967f45f6513a38ffc42d6ba9bf230bd40e8f53b16363c7eb4fd2deb9a44",
    "DestroyedBlackFunds": "0x61e6e66b0d6339b2980aecc6ccc0039736791f0ccde9ed512e789a7fbdd698c6",
    "CreateMarket": "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac",
    "Borrow": "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43",
    "Repay": "0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09",
    "Liquidate": "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41",
}
ACCRUE = parse_event("AccrueInterest(bytes32 indexed id, uint256 prevBorrowRate, uint256 interest, uint256 feeShares)")
TRANSFER = parse_event("Transfer(address indexed from, address indexed to, uint256 value)")

MARKET_A, MARKET_B = "0x" + "aa" * 32, "0x" + "bb" * 32
ALICE, BOB, CAROL = "0x" + "a1" * 20, "0x" + "b0" * 20, "0x" + "c0" * 20
BUNDLER, LIQUIDATOR = "0x" + "bd" * 20, "0x" + "1d" * 20
LOAN, COLLATERAL, ORACLE, IRM = ("0x" + x * 20 for x in ("e1", "e2", "e3", "e4"))
MINTER = "0x" + "77" * 20
SUPPLY0 = {"USDC": 25_000_000_000 * 10**6, "USDT": 90_000_000_000 * 10**6}


def ev(declarations, name):
    return next(parse_event(d) for d in declarations if d.startswith(name + "("))


def t(x):
    return "0x" + word(x)


def check(report, text):
    return next(c for c in report["checks"] if text in c["check"])


def test_declarations_match_the_published_topics():
    for name, topic in PUBLISHED.items():
        spec = ev(MORPHO_EVENTS, name) if name in ("CreateMarket", "Borrow", "Repay", "Liquidate") else \
            ev(TOKEN_EVENTS["fiat_token"] + TOKEN_EVENTS["tether"], name)
        assert spec.topic0 == topic, name


def world(settings, store, *, drop: str | None = None, unlogged_mint: int = 0):
    """Morpho Blue with two markets and five borrowing events, USDC and USDT with mints and burns either side of
    the end of January. `drop` leaves one Morpho log out of what the endpoint returns (the contract still counts
    it); `unlogged_mint` adds USDC that the contract counts but no log shows."""
    s = dataclasses.replace(settings, comets={}, history_start=dt.date(2024, 1, 30), state_start=dt.date(2024, 1, 30),
                            extraction_end=dt.date(2024, 2, 2))
    chain = FakeChain(utc(2024, 1, 29, 20), days=5)
    client = FakeClient(chain)

    def blk(m, d, h):
        target = to_unix(utc(2024, m, d, h))
        return next(n for n in range(chain.first, chain.head) if chain.timestamp(n) >= target)

    morpho = s.morpho.address
    w = {"deploy": blk(1, 30, 2)}
    client.code_from[morpho] = w["deploy"]
    params = "0x" + word(LOAN) + word(COLLATERAL) + word(ORACLE) + word(IRM) + word(86 * 10**16)
    cm, bo, re, li = (ev(MORPHO_EVENTS, n) for n in ("CreateMarket", "Borrow", "Repay", "Liquidate"))
    b = {k: blk(*v) for k, v in {"a": (1, 30, 3), "alice": (1, 30, 10), "bob": (1, 31, 12), "repay": (2, 1, 3),
                                 "b": (2, 1, 5), "carol": (2, 1, 6), "liq": (2, 2, 9)}.items()}
    w.update(b)
    logs = {
        "create_a": raw_log(b["a"], 1, morpho, [cm.topic0, MARKET_A], params),
        "alice": raw_log(b["alice"], 2, morpho, [bo.topic0, MARKET_A, t(ALICE), t(ALICE)],
                         "0x" + word(BUNDLER) + word(1000 * 10**6) + word(1000 * 10**12)),
        "accrue": raw_log(b["alice"], 1, morpho, [ACCRUE.topic0, MARKET_A], "0x" + word(5) + word(0) + word(0)),
        "bob": raw_log(b["bob"], 3, morpho, [bo.topic0, MARKET_A, t(BOB), t(BOB)],
                       "0x" + word(BOB) + word(500 * 10**6) + word(500 * 10**12)),
        "repay": raw_log(b["repay"], 4, morpho, [re.topic0, MARKET_A, t(BUNDLER), t(ALICE)],
                         "0x" + word(400 * 10**6) + word(400 * 10**12)),
        "create_b": raw_log(b["b"], 5, morpho, [cm.topic0, MARKET_B], params),
        "carol": raw_log(b["carol"], 6, morpho, [bo.topic0, MARKET_B, t(CAROL), t(BUNDLER)],
                         "0x" + word(BUNDLER) + word(70 * 10**6) + word(70 * 10**12)),
        "liq": raw_log(b["liq"], 7, morpho, [li.topic0, MARKET_A, t(LIQUIDATOR), t(BOB)],
                       "0x" + word(300 * 10**6) + word(300 * 10**12) + word(10**18) + word(200 * 10**6)
                       + word(200 * 10**12)),
    }
    truth = [(b["alice"], MARKET_A, ALICE, 1000 * 10**12), (b["bob"], MARKET_A, BOB, 500 * 10**12),
             (b["repay"], MARKET_A, ALICE, -400 * 10**12), (b["carol"], MARKET_B, CAROL, 70 * 10**12),
             (b["liq"], MARKET_A, BOB, -500 * 10**12)]

    def shares(block, market, who=None):
        return sum(c for at, m, x, c in truth if at <= block and m == market and (who is None or x == who))

    client.register(morpho, selector("market(bytes32)"), lambda a, blk_: encode(
        ["uint128"] * 6, [10**12, 10**18, 5 * 10**11, shares(blk_, "0x" + a[:32].hex()), 1, 0]))
    client.register(morpho, selector("position(bytes32,address)"), lambda a, blk_: encode(
        ["uint256", "uint128", "uint128"], [0, shares(blk_, "0x" + a[:32].hex(), "0x" + a[44:64].hex()), 10**18]))

    # --- stablecoins
    usdc, usdt = (next(x.address for x in s.issuance if x.key == k) for k in ("USDC", "USDT"))
    mint, burn = ev(TOKEN_EVENTS["fiat_token"], "Mint"), ev(TOKEN_EVENTS["fiat_token"], "Burn")
    issue, redeem, destroy = (ev(TOKEN_EVENTS["tether"], n) for n in ("Issue", "Redeem", "DestroyedBlackFunds"))
    s1, s2, s3 = blk(1, 30, 6), blk(1, 31, 20), blk(2, 1, 9)
    w.update(s1=s1, s2=s2, s3=s3)
    token_logs = [
        raw_log(s1, 10, usdc, [mint.topic0, t(MINTER), t(ALICE)], "0x" + word(5_000_000 * 10**6)),
        raw_log(s1, 11, usdc, [TRANSFER.topic0, t(0), t(ALICE)], "0x" + word(5_000_000 * 10**6)),
        raw_log(s2, 10, usdc, [burn.topic0, t(MINTER)], "0x" + word(2_000_000 * 10**6)),
        raw_log(s1, 12, usdt, [issue.topic0], "0x" + word(1_000_000_000 * 10**6)),
        raw_log(s3, 10, usdt, [redeem.topic0], "0x" + word(300_000_000 * 10**6)),
        raw_log(s3, 11, usdt, [destroy.topic0], "0x" + word(BOB) + word(12_345 * 10**6)),
    ]
    moves = {"USDC": [(s1, 5_000_000 * 10**6), (s2, -2_000_000 * 10**6), (s3, unlogged_mint)],
             "USDT": [(s1, 1_000_000_000 * 10**6), (s3, -300_000_000 * 10**6), (s3, -12_345 * 10**6)]}
    for key, address in (("USDC", usdc), ("USDT", usdt)):
        client.register(address, selector("totalSupply()"), lambda a, blk_, key=key: encode(
            ["uint256"], [SUPPLY0[key] + sum(x for at, x in moves[key] if at <= blk_)]))

    client.logs = [v for k, v in logs.items() if k != drop] + token_logs
    build_hour_blocks(s, client, store)
    return s, client, HourIndex.from_store(store), w


def test_sources_are_configured(settings):
    assert settings.morpho.address == "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
    assert [(x.key, x.standard) for x in settings.issuance] == [("USDC", "fiat_token"), ("USDT", "tether")]


def test_morpho_borrows_offline(settings, store):
    s, client, hidx, w = world(settings, store)
    deploy = deploy_block(s, client, hidx)
    assert deploy == w["deploy"]
    months = morpho_months(s, hidx, deploy)
    assert months == ["2024-01", "2024-02"]
    out = build_morpho(s, client, store, hidx, months, deploy)
    assert [o["status"] for o in out] == ["built"] * 6
    assert all(o["status"] == "skipped (complete)" for o in build_morpho(s, client, store, hidx, months, deploy))

    rows = sorted(store.read_all(R19).to_pylist(), key=lambda r: r["block_number"])
    assert [(r["event"], r["borrower"], int(r["borrow_shares_change"])) for r in rows] == [
        ("Borrow", ALICE, 1000 * 10**12), ("Borrow", BOB, 500 * 10**12), ("Repay", ALICE, -400 * 10**12),
        ("Borrow", CAROL, 70 * 10**12), ("Liquidate", BOB, -500 * 10**12)]
    alice, carol, liq = rows[0], rows[3], rows[4]
    assert (alice["caller"], alice["receiver"], alice["assets"]) == (BUNDLER, ALICE, str(1000 * 10**6))
    assert (carol["borrower"], carol["receiver"]) == (CAROL, BUNDLER)  # the debt is the onBehalf's, not the caller's
    assert (liq["shares"], liq["bad_debt_shares"], liq["seized_assets"]) == (str(300 * 10**12), str(200 * 10**12),
                                                                             str(10**18))
    assert json.loads(liq["args_json"])["badDebtShares"] == str(200 * 10**12)
    markets = store.read_all(R19_MARKETS).to_pylist()
    assert [(m["market_id"], m["loan_token"], m["collateral_token"], m["lltv"]) for m in markets] == [
        (MARKET_A, LOAN, COLLATERAL, str(86 * 10**16)), (MARKET_B, LOAN, COLLATERAL, str(86 * 10**16))]

    jan = store.read(store.partition(R19_READS, month="2024-01")).to_pylist()
    assert [(r["kind"], r["market_id"]) for r in jan if r["kind"] == "market"] == [("market", MARKET_A)]
    assert {(r["market_id"], r["borrower"]) for r in jan if r["kind"] == "position"} == {(MARKET_A, ALICE),
                                                                                         (MARKET_A, BOB)}
    feb = store.read(store.partition(R19_READS, month="2024-02")).to_pylist()
    assert sorted(r["market_id"] for r in feb if r["kind"] == "market") == [MARKET_A, MARKET_B]
    assert all(r["read_ok"] for r in jan + feb)
    assert qa_morpho(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_morpho.json").read_text())
    assert check(report, "each market's borrow shares")["detail"] == "3 market-months compared, 0 differ"
    assert check(report, "each sampled borrower")["detail"] == "5 positions compared, 0 differ"


def test_morpho_check_catches_a_log_the_endpoint_missed(settings, store):
    s, client, hidx, _w = world(settings, store, drop="bob")
    deploy = deploy_block(s, client, hidx)
    build_morpho(s, client, store, hidx, morpho_months(s, hidx, deploy), deploy)
    assert not qa_morpho(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_morpho.json").read_text())
    failed = [c["check"] for c in report["checks"] if not c["pass"]]
    assert failed == [check(report, k)["check"] for k in ("each market's borrow shares", "each sampled borrower",
                                                          "no position goes below zero")]
    assert report["tables"]["Differences from the contract (first 50)"][0]["contract"] == str(1500 * 10**12)


def test_sample_is_deterministic_and_capped():
    rows = [{"market_id": MARKET_A, "borrower": "0x" + f"{i:040x}"} for i in range(60)]
    first = sample_pairs(rows, "2024-01")
    assert len(first) == 25 and first == sample_pairs(list(reversed(rows)), "2024-01")
    assert first != sample_pairs(rows, "2024-02")


def test_stablecoin_issuance_offline(settings, store):
    s, client, hidx, _w = world(settings, store)
    months = issuance_months(s)
    assert months == ["2024-01", "2024-02"]
    out = build_issuance(s, client, store, hidx, months)
    assert [o["status"] for o in out] == ["built"] * 6
    rows = sorted(store.read_all(R12_SUPPLY).to_pylist(), key=lambda r: (r["block_number"], r["log_index"]))
    assert [(r["token"], r["event"], r["kind"], int(r["amount"]) // 10**6, r["account"]) for r in rows] == [
        ("USDC", "Mint", "mint", 5_000_000, ALICE), ("USDT", "Issue", "mint", 1_000_000_000, None),
        ("USDC", "Burn", "burn", 2_000_000, MINTER), ("USDT", "Redeem", "burn", 300_000_000, None),
        ("USDT", "DestroyedBlackFunds", "destroyed", 12_345, BOB)]  # the Transfer log is not read
    assert rows[0]["minter"] == MINTER
    totals = store.read(store.partition(R12_TOTAL, month="2024-01")).to_pylist()
    assert len(totals) == 4 and all(r["read_ok"] for r in totals)
    assert qa_issuance(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_issuance.json").read_text())
    feb = next(r for r in report["tables"]["Token-months (amounts in millions)"]
               if r["token"] == "USDT" and r["month"] == "2024-02")
    assert (feb["burns"], feb["destroyed"], feb["net_m"], feb["agrees"]) == (1, 1, -300.01, True)


def test_issuance_check_catches_supply_no_log_explains(settings, store):
    s, client, hidx, _w = world(settings, store, unlogged_mint=7 * 10**6)
    build_issuance(s, client, store, hidx, issuance_months(s))
    assert not qa_issuance(s, store, hidx)
    report = json.loads((s.reports_dir / "qa" / "chunk6_issuance.json").read_text())
    bad = [r for r in report["tables"]["Token-months (amounts in millions)"] if not r["agrees"]]
    assert [(r["token"], r["month"]) for r in bad] == [("USDC", "2024-02")]
