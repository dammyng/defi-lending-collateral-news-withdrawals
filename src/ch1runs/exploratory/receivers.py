"""Exploratory, beside H5 (asked for on 30 October 2026, after notebook 10's run): to whom the stranded suppliers of a
full pool transferred their aTokens. Notebook 10 found that Core WETH's stranded pure suppliers moved 37% of their
balance out of the pool as aTokens in its spell of April 2026 and the day after, against 2% by borrowing in other
pools. A transfer moves the claim; whether it is a sale, a move between one holder's wallets, or collateral for
borrowing done elsewhere is read from who received it and what the receiver did next.

For each spell of six full hours or more (H5's `contagion.spells`, `MIN_SPELL`), the stranded pure suppliers of its
first hour (`contagion.suppliers_at`) and their transfers of the pool's aTokens out (D1's `transfer` rows whose change
is negative) in the spell and the day after it. Each transfer's receiver (D1's `counterparty`) is classed, first match
first:

* *an exchange or a protocol's own account*: R15 types `exchange`, `treasury`, `d3m` or `liquidity_layer` (D3's type
  at the hour of the transfer);
* *borrowed against it*: the receiver borrowed in the market (D1's borrow rows, any reserve) after receiving, within
  the window;
* *withdrew it*: the receiver withdrew from the pool after receiving, within the window;
* *passed it on*: the receiver transferred the pool's aTokens out again, within the window;
* *held it*: none of these.

Reported, in dollars at the pool's price at the spell's start: the transfers by class, and by the receiver's type
(plain, smart wallet, vault, other contract, exchange and the like, unknown); the share sent in transactions the
supplier sent itself (D1's `tx_from`) and the share inside a call to another contract than the aToken (`tx_to`); and the
largest receivers with R15's label. Whether a receiver is the sender's own wallet cannot be told from the chain alone:
a plain wallet that held it may be either. No reading: a description.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ch1runs.exploratory import contagion as C

CLASSES = ["an exchange or a protocol's own account", "borrowed against it", "withdrew it", "passed it on",
           "held it"]
OWNERS = ("exchange", "treasury", "d3m", "liquidity_layer")
LABELS = "raw/R15_wallet_labels"
TOP = 15


def transfers_out(settings, market: str, reserve: str, owners: list[str], start, end) -> pd.DataFrame:
    """The `owners`' transfers of the pool's aTokens out in [start, end): block, hour, transaction, amount in tokens,
    the receiver, the transaction's sender and the account it called."""
    frame = pd.DataFrame({"owner": pd.Series(sorted(set(owners)), dtype=object)})
    d = C._query(settings, C.LEDGER, ("market", "month"),
                 "lower(t.owner) AS owner, lower(t.counterparty) AS receiver, lower(t.tx_from) AS tx_from, "
                 "lower(t.tx_to) AS tx_to, lower(t.reserve) AS reserve, t.block_number, t.log_index, t.hour_utc, "
                 "t.transaction_hash, CAST(t.scaled_change AS DOUBLE) AS sc, CAST(t.\"index\" AS DOUBLE) AS idx",
                 f"t.market = '{market}' AND lower(t.reserve) = '{reserve}' AND t.token_type = 'atoken' AND "
                 "t.channel = 'transfer' AND CAST(t.scaled_change AS DOUBLE) < 0 AND "
                 "lower(t.owner) IN (SELECT owner FROM owners) AND " + C._between(start, end, months=True),
                 {"owners": frame}, columns=["owner", "receiver", "tx_from", "tx_to", "reserve", "block_number",
                                             "log_index", "hour_utc", "transaction_hash", "sc", "idx"])
    dec = 10.0 ** float(C.H.reserve_decimals(settings).get(reserve, np.nan))
    d["tokens"] = -d["sc"].astype(float) * d["idx"].astype(float) / 1e27 / dec
    d["hour_utc"] = C.H._utc(d["hour_utc"])
    for c in ("owner", "receiver", "tx_from", "tx_to"):
        d[c] = d[c].astype(str)
    return d.drop(columns=["sc", "idx"]).reset_index(drop=True)


def a_token(settings, market: str, reserve: str) -> str | None:
    """The pool's aToken (registry/reserves.parquet)."""
    path = Path(settings.data_dir) / "registry" / "reserves.parquet"
    if not path.is_file():
        return None
    r = pd.read_parquet(path, columns=["market", "reserve", "a_token"])
    r = r[(r["market"] == market) & (r["reserve"].str.lower() == reserve)]
    return str(r["a_token"].iloc[0]).lower() if len(r) else None


def labels(settings, addresses) -> pd.Series:
    """R15's label of each address (its last row's `detail`, else its type)."""
    frame = pd.DataFrame({"owner": pd.Series(sorted(set(addresses)), dtype=object)})
    d = C._query(settings, LABELS, (), "lower(t.address) AS address, t.type, t.detail, t.valid_to_block",
                 "lower(t.address) IN (SELECT owner FROM owners)", {"owners": frame},
                 columns=["address", "type", "detail", "valid_to_block"])
    if d.empty:
        return pd.Series(dtype=object)
    d = d.sort_values("valid_to_block").drop_duplicates("address", keep="last")
    return d.set_index("address").apply(lambda r: r["detail"] if isinstance(r["detail"], str) and r["detail"]
                                        else r["type"], axis=1)


def classify(settings, market: str, reserve: str, tr: pd.DataFrame, end) -> pd.DataFrame:
    """Each transfer's class (the module's head) and the receiver's type."""
    tr = tr.copy()
    if tr.empty:
        tr["class"], tr["type"] = [], []
        return tr
    receivers = pd.DataFrame({"owner": pd.Series(sorted(set(tr["receiver"])), dtype=object)})
    later = C.ledger_rows(settings, f"t.market = '{market}' AND lower(t.owner) IN (SELECT owner FROM owners) AND "
                          + C._between(tr["hour_utc"].min(), end, months=True), {"owners": receivers})
    later["owner"] = later["owner"].astype(str)
    status = C.status_at(settings, tr[["receiver", "hour_utc"]].rename(columns={"receiver": "owner",
                                                                                "hour_utc": "at"}))
    tr["wallet_type"] = status["wallet_type"].to_numpy()
    tr["type"] = ["exchange or protocol" if t in OWNERS else C.type_group(t) for t in tr["wallet_type"]]

    def after(kind) -> np.ndarray:
        rows = later[kind(later)][["owner", "block_number"]]
        last = rows.groupby("owner")["block_number"].max()        # the receiver's last such row in the window
        return np.array([(r in last.index) and last[r] > b for r, b in zip(tr["receiver"], tr["block_number"],
                                                                              strict=True)])

    borrowed = after(lambda x: (x["channel"] == "borrow") & x["token_type"].isin(["vdebt", "sdebt"]))
    withdrew = after(lambda x: (x["channel"] == "withdrawal") & (x["reserve"] == reserve)
                     & (x["token_type"] == "atoken"))
    passed = after(lambda x: (x["channel"] == "transfer") & (x["reserve"] == reserve) & (x["token_type"] == "atoken")
                   & (x["sign"] < 0))
    owner_type = tr["wallet_type"].isin(OWNERS).to_numpy()
    tr["class"] = np.select([owner_type, borrowed, withdrew, passed], CLASSES[:4], CLASSES[4])
    return tr


def run(settings, window: str = "confirmatory") -> dict:
    """For each spell of six full hours or more: the transfers out by class and by the receiver's type, the shares
    sent by the supplier itself and inside another contract's call, and the largest receivers."""
    C.common.check_window(settings, window)
    start, end = C.data.windows(settings)[window]
    pools = C.lending_pools(settings)
    st = C.pool_hours(settings, start - C.DAY, end + 2 * C.DAY)
    sp = C.spells(C.full_hours(st[(st["hour_utc"] >= start) & (st["hour_utc"] < end)], pools))
    price = st.set_index(["market", "reserve", "hour_utc"])["price_usd"]
    by_class, by_type, top, how = [], [], [], []
    for s in sp[sp["hours"] >= C.MIN_SPELL].itertuples(index=False):
        px = float(price.get((s.market, s.reserve, s.start), np.nan))
        sup = C.suppliers_at(settings, s.market, s.reserve, s.start, px)
        sup = sup[sup["pure"]]
        if sup.empty:
            continue
        stop = s.last + C.HOUR + C.DAY
        tr = transfers_out(settings, s.market, s.reserve, list(sup["owner"]), s.start, stop)
        if tr.empty:
            continue
        tr = classify(settings, s.market, s.reserve, tr, stop)
        tr["usd"] = tr["tokens"] * px
        key = {"market": s.market, "pool": s.symbol, "spell starts": s.start}
        total, bal = float(tr["usd"].sum()), float(sup["usd"].sum())
        by_class.append({**key, "transferred ($m)": total / 1e6, "share of the stranded balance": total / bal,
                         **{k: float(tr.loc[tr["class"] == k, "usd"].sum()) / total for k in CLASSES}})
        by_type.append({**key, **(tr.groupby("type")["usd"].sum() / total).to_dict()})
        token = a_token(settings, s.market, s.reserve)
        how.append({**key, "sent by the supplier itself": float(tr.loc[tr["tx_from"] == tr["owner"], "usd"].sum())
                    / total, "inside a call to another contract": float(tr.loc[tr["tx_to"] != token, "usd"].sum())
                    / total, "transfers": len(tr), "senders": tr["owner"].nunique(),
                    "receivers": tr["receiver"].nunique()})
        g = tr.groupby("receiver").agg(usd=("usd", "sum"), senders=("owner", "nunique"),
                                       cls=("class", lambda c: c.value_counts().index[0]),
                                       type=("type", "first"), called=("tx_to", lambda c: c.value_counts().index[0]))
        g = g.sort_values("usd", ascending=False).head(TOP)
        lab = labels(settings, [*g.index, *g["called"]])
        for r, row in g.iterrows():
            top.append({**key, "receiver": r, "received ($m)": row["usd"] / 1e6, "share": row["usd"] / total,
                        "senders": row["senders"], "class": row["cls"], "type": row["type"],
                        "label": lab.get(r), "the call went to": lab.get(row["called"], row["called"])})
    return {"window": window, "by class": pd.DataFrame(by_class), "by type": pd.DataFrame(by_type).fillna(0.0),
            "how": pd.DataFrame(how), "largest receivers": pd.DataFrame(top)}
