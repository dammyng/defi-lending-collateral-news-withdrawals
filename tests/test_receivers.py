"""Where a full pool's stranded suppliers sent their aTokens (ch1runs.exploratory.receivers), on test_contagion's
Aave Core: during WETH's full day, one stranded supplier sends 2 aWETH to a wallet that then borrows USDC against it,
another sends 0.5 aWETH to an exchange through a router."""

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("duckdb")
import decimal  # noqa: E402

import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from test_contagion import FULL_FROM, USDC, USDT, WETH, A, B, world  # noqa: E402

from ch1runs.exploratory import contagion as C  # noqa: E402
from ch1runs.exploratory import receivers as R  # noqa: E402

R1, EX, ROUTER = "0x" + "71" * 20, "0x" + "e7" * 20, "0x" + "40" * 20
AWETH = "0x" + "ae" * 20
DECIMALS = ("scaled_change", "index", "balance_after_tx")


def _rewrite(settings):
    """test_contagion's November with the transfers' other ends, senders and calls, and the receivers' rows."""
    path = settings.data_dir / C.LEDGER / "market=aave_core" / "month=2023-11" / "part-0.parquet"
    d = pq.read_table(path).to_pandas()
    for c in ("counterparty", "tx_from", "tx_to"):
        d[c] = None
    a_out = (d["owner"] == A) & (d["channel"] == "transfer")
    d.loc[a_out, ["counterparty", "tx_from", "tx_to"]] = [R1, A, AWETH]
    noon = FULL_FROM + pd.Timedelta(hours=2)

    def row(owner, reserve, hours, channel, tokens, token="atoken", counterparty=None, tx_from=None, tx_to=None,
            tx="0x"):
        when = noon + pd.Timedelta(hours=hours)
        unit = 10.0 ** (18 if reserve == WETH else 6)
        return {"market": "aave_core", "block_number": 18_000_000 + int((when - pd.Timestamp("2023-11-01", tz="UTC"))
                                                                         / pd.Timedelta(hours=1)) * 300 + 10,
                "hour_utc": when, "transaction_hash": tx, "transaction_index": 0, "log_index": 900 + hours, "part": 1,
                "reserve": reserve, "token_type": token, "owner": owner, "channel": channel,
                "scaled_change": tokens * unit, "index": 1e27, "balance_after_tx": abs(tokens) * unit,
                "counterparty": counterparty, "tx_from": tx_from, "tx_to": tx_to}

    extra = pd.DataFrame([row(R1, WETH, 3, "transfer", 2.0, counterparty=A, tx_from=A, tx_to=AWETH, tx="0xa1"),
                          row(R1, USDC, 5, "borrow", 500.0, token="vdebt", tx_from=R1, tx="0xa2"),
                          row(B, WETH, 6, "transfer", -0.5, counterparty=EX, tx_from=B, tx_to=ROUTER, tx="0xa3"),
                          row(EX, WETH, 6, "transfer", 0.5, counterparty=B, tx_from=B, tx_to=ROUTER, tx="0xa3")])
    d = pd.concat([d, extra], ignore_index=True)
    d["hour_utc"] = pd.to_datetime(d["hour_utc"], utc=True)
    t = pa.Table.from_pandas(d.drop(columns=[c for c in (*DECIMALS, "month") if c in d]), preserve_index=False)
    for c in DECIMALS:
        t = t.append_column(c, pa.array([decimal.Decimal(round(float(x))) for x in d[c]], pa.decimal128(38, 0)))
    pq.write_table(t, path)
    d3 = settings.data_dir / C.D3 / "month=2023-11" / "part-0.parquet"
    s = pq.read_table(d3).to_pandas()
    lo = pd.Timestamp("2023-11-01", tz="UTC")
    add = pd.DataFrame({"wallet": [R1, EX], "from_utc": [lo, lo], "to_utc": [lo + pd.offsets.MonthBegin(1)] * 2,
                        "pure": [True, True], "wallet_type": ["plain", "exchange"]})
    pq.write_table(pa.Table.from_pandas(pd.concat([s.drop(columns=[c for c in ("month",) if c in s]), add]),
                                        preserve_index=False), d3)
    reg = settings.data_dir / "registry" / "reserves.parquet"
    r = pd.read_parquet(reg)
    r["a_token"] = [AWETH if x == WETH else "0x" + "00" * 20 for x in r["reserve"]]
    r.to_parquet(reg)
    pd.DataFrame({"address": [EX, ROUTER], "type": ["exchange", "contract"], "detail": ["An exchange", "A router"],
                  "valid_to_block": [1, 1]}).to_parquet(settings.data_dir / R.LABELS / "part-0.parquet")


def test_the_receivers_of_a_full_pools_atokens(settings):
    world(settings)
    (settings.data_dir / R.LABELS).mkdir(parents=True, exist_ok=True)
    _rewrite(settings)
    r = R.run(settings, "pilot")
    c = r["by class"].iloc[0]
    assert c["transferred ($m)"] == pytest.approx(2.5 * 2000 / 1e6)
    assert c["borrowed against it"] == pytest.approx(0.8) and c["an exchange or a protocol's own account"] == \
        pytest.approx(0.2) and c["held it"] == 0
    t = r["by type"].iloc[0]
    assert t["plain"] == pytest.approx(0.8) and t["exchange or protocol"] == pytest.approx(0.2)
    h = r["how"].iloc[0]
    assert h["sent by the supplier itself"] == pytest.approx(1.0)
    assert h["inside a call to another contract"] == pytest.approx(0.2) and h["receivers"] == 2
    top = r["largest receivers"].set_index("receiver")
    assert top.loc[R1, "class"] == "borrowed against it" and top.loc[EX, "label"] == "An exchange"
    assert top.loc[EX, "the call went to"] == "A router" and set(R.CLASSES) >= set(top["class"])
    assert USDT and pd.Timestamp(r["by class"].iloc[0]["spell starts"]) == FULL_FROM
