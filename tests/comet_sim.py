"""A model of a Compound v3 market for the ledger tests (chunk 7), after compound-finance/comet's Comet.sol
(read on 22 Oct 2026): accrual on every base action, signed principals, the supply-side Transfer events, absorb,
and R07's hourly reads (totalsBasic, getSupplyRate at the stored state).
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections import defaultdict

import pyarrow as pa

from ch1runs.comet import (
    ASSET_SCHEMA,
    ASSETS_FILE,
    MARKET_SCHEMA,
    MARKETS_FILE,
    R06,
    R06_CONFIG,
    R06_CONFIG_SCHEMA,
    R06_SCHEMA,
    R07,
    R07_COLLATERAL,
    R07_SCHEMA,
    R07C_SCHEMA,
)
from ch1runs.timeindex import SCHEMA as R01_SCHEMA
from ch1runs.timeindex import TABLE as R01
from ch1runs.tx_meta import R13
from ch1runs.util import ZERO_ADDRESS, month_key

S, F = 10**15, 10**18
LIQUIDATION_FACTOR = 95 * 10**16  # the one collateral's, 0.95


def addr(tag: str) -> str:
    return "0x" + hashlib.sha256(tag.encode()).hexdigest()[:40]


class CometSim:
    def __init__(self, market="comet_usdc", comet=None, base=None, start=dt.datetime(2023, 9, 29, tzinfo=dt.UTC),
                 first_block=18_200_000):
        self.market, self.comet = market, comet or addr("comet")
        self.base = base or addr("usdc")
        self.collateral = addr("weth-collateral")
        self.block, self.ts = first_block, int(start.timestamp())
        self.block_ts = {self.block: self.ts}
        self.deploy_block = first_block
        self.isi, self.ibi, self.tsb, self.tbb = S, S, 0, 0
        self.last = self.ts
        self.p = defaultdict(int)
        self.kink, self.s_low, self.s_high, self.b_base, self.b_low, self.b_high = (
            9 * 10**17, 1_500_000_000, 50_000_000_000, 300_000_000, 1_700_000_000, 60_000_000_000)
        self.r06, self.r13, self.r07, self.r06_config = [], [], [], []
        self.log_index, self.tx, self.n = 0, None, 0

    # ------------------------------------------------------------ chain
    def next_block(self, blocks=1):
        self.block += blocks
        self.ts += 12 * blocks
        self.block_ts[self.block] = self.ts
        self.log_index = 0

    def begin(self, sender):
        self.n += 1
        self.tx = "0x" + hashlib.sha256(f"{self.market}-{self.n}".encode()).hexdigest()
        self.r13.append({"transaction_hash": self.tx, "from_address": sender, "to_address": self.comet,
                         "block_number": self.block})

    def emit(self, event, **values):
        row = {"market": self.market, "block_number": self.block, "hour_utc": self.ts - self.ts % 3600,
               "transaction_hash": self.tx, "transaction_index": self.n % 100, "log_index": self.log_index,
               "contract": self.comet, "event": event, "args_json": "{}"}
        row.update({k: str(v) if isinstance(v, int) else v for k, v in values.items()})
        self.log_index += 1
        self.r06.append(row)

    # ------------------------------------------------------------ Comet's maths
    def pv(self, p):
        return p * self.isi // S if p >= 0 else -(-p * self.ibi // S)

    def principal_of(self, balance):
        return balance * S // self.isi if balance >= 0 else -((-balance * S + self.ibi - 1) // self.ibi)

    def utilization(self):
        supply = self.tsb * self.isi // S
        borrow = self.tbb * self.ibi // S
        return 0 if supply == 0 else borrow * F // supply

    def rates(self):
        u = self.utilization()
        if u <= self.kink:
            rs, rb = self.s_low * u // F, self.b_base + self.b_low * u // F
        else:
            rs = self.s_low * self.kink // F + self.s_high * (u - self.kink) // F
            rb = self.b_base + self.b_low * self.kink // F + self.b_high * (u - self.kink) // F
        return rs, rb

    def accrue(self):
        dt_ = self.ts - self.last
        if dt_ > 0:
            rs, rb = self.rates()
            self.isi += self.isi * (rs * dt_) // F
            self.ibi += self.ibi * (rb * dt_) // F
            self.last = self.ts

    @staticmethod
    def repay_supply(old, new):
        if new < old:
            return 0, 0
        if new <= 0:
            return new - old, 0
        if old >= 0:
            return 0, new - old
        return -old, new

    @staticmethod
    def withdraw_borrow(old, new):
        if new > old:
            return 0, 0
        if new >= 0:
            return old - new, 0
        if old <= 0:
            return 0, old - new
        return old, -new

    # ------------------------------------------------------------ actions
    def supply(self, frm, dst, amount):
        self.begin(frm)
        self.accrue()
        old = self.p[dst]
        new = self.principal_of(self.pv(old) + amount)
        repay, sup = self.repay_supply(old, new)
        self.tsb += sup
        self.tbb -= repay
        self.p[dst] = new
        self.emit("Supply", from_address=frm, to_address=dst, amount=amount)
        if sup:
            self.emit("Transfer", from_address=ZERO_ADDRESS, to_address=dst, amount=sup * self.isi // S)

    def withdraw(self, src, to, amount):
        self.begin(src)
        self.accrue()
        old = self.p[src]
        if amount == "max":
            amount = self.pv(old) if old > 0 else 0
        new = self.principal_of(self.pv(old) - amount)
        wd, borrow = self.withdraw_borrow(old, new)
        self.tsb -= wd
        self.tbb += borrow
        self.p[src] = new
        self.emit("Withdraw", from_address=src, to_address=to, amount=amount)
        if wd:
            self.emit("Transfer", from_address=src, to_address=ZERO_ADDRESS, amount=wd * self.isi // S)
        return amount

    def transfer(self, src, dst, amount):
        self.begin(src)
        self.accrue()
        so, do = self.p[src], self.p[dst]
        sn = self.principal_of(self.pv(so) - amount)
        dn = self.principal_of(self.pv(do) + amount)
        wd, borrow = self.withdraw_borrow(so, sn)
        repay, sup = self.repay_supply(do, dn)
        self.tsb = self.tsb + sup - wd
        self.tbb = self.tbb + borrow - repay
        self.p[src], self.p[dst] = sn, dn
        if wd:
            self.emit("Transfer", from_address=src, to_address=ZERO_ADDRESS, amount=wd * self.isi // S)
        if sup:
            self.emit("Transfer", from_address=ZERO_ADDRESS, to_address=dst, amount=sup * self.isi // S)

    def absorb(self, absorber, account, collateral_value, transfer=True):
        """`transfer=False`: Comet's first implementation (2022), which emitted no Transfer for the supply an
        absorption leaves the borrower."""
        self.begin(absorber)
        self.accrue()
        old = self.p[account]
        old_bal = self.pv(old)
        new_bal = max(0, old_bal + collateral_value)
        new = self.principal_of(new_bal)
        self.p[account] = new
        repay, sup = self.repay_supply(old, new)
        self.tsb += sup
        self.tbb -= repay
        # dollar values with 8 decimals, the base asset (6 decimals) at one dollar; `collateral_value` is the
        # collateral's value at its liquidation factor
        self.emit("AbsorbCollateral", absorber=absorber, borrower=account, asset=self.collateral,
                  usd_value=collateral_value * 100 * F // LIQUIDATION_FACTOR)
        self.emit("AbsorbDebt", absorber=absorber, borrower=account, base_paid_out=new_bal - old_bal,
                  usd_value=(new_bal - old_bal) * 100)
        if new > 0 and transfer:
            self.emit("Transfer", from_address=ZERO_ADDRESS, to_address=account, amount=new * self.isi // S)

    def accrue_account(self, who):
        """An accrual no event shows (reward claims call accrueAccount)."""
        self.begin(who)
        self.accrue()

    def upgrade(self, **curve):
        """Governance upgrades the market to an implementation with another rate curve: `Upgraded` on the proxy
        and no accrual, so the next accrual applies the new curve to all the time since the last one."""
        self.begin(addr("timelock"))
        for name, value in curve.items():
            setattr(self, name, value)
        self.r06_config.append({"market": self.market, "block_number": self.block, "hour_utc": self.ts - self.ts % 3600,
                                "transaction_hash": self.tx, "transaction_index": self.n % 100,
                                "log_index": self.log_index, "contract": self.comet, "event": "Upgraded",
                                "contract_role": "comet", "asset": None, "parameter": "implementation",
                                "old_value": None, "new_value": addr(f"implementation-{self.n}"), "args_json": "{}"})
        self.log_index += 1

    # ------------------------------------------------------------ R07 and the files
    def read_r07(self, t):
        """What R07 reads at B(T): the stored indexes, totals and last accrual, and the rates at that state."""
        rs, rb = self.rates()
        return {"market": self.market, "snapshot_utc": t, "block_number": self.block, "comet": self.comet,
                "base_token": self.base, "base_supply_index": str(self.isi), "base_borrow_index": str(self.ibi),
                "total_supply_base": str(self.tsb), "total_borrow_base": str(self.tbb), "last_accrual_time": self.last,
                "supply_rate": str(rs), "borrow_rate": str(rb), "failed_reads": None,
                "supply_kink": str(self.kink), "supply_per_second_interest_rate_slope_low": str(self.s_low),
                "supply_per_second_interest_rate_slope_high": str(self.s_high),
                "supply_per_second_interest_rate_base": "0", "borrow_kink": str(self.kink),
                "borrow_per_second_interest_rate_slope_low": str(self.b_low),
                "borrow_per_second_interest_rate_slope_high": str(self.b_high),
                "borrow_per_second_interest_rate_base": str(self.b_base)}

    def run_to(self, t_end, step):
        """Advance block by block to t_end, calling step() in each block, and read R07 at every boundary."""
        while self.ts < t_end:
            nxt = self.ts - self.ts % 3600 + 3600
            if self.ts + 12 >= nxt:  # the block before the boundary: read the state after it
                self.r07.append(self.read_r07(nxt))
            self.next_block()
            step()

    def write(self, store):
        blocks = sorted(self.block_ts)
        ts = [self.block_ts[b] for b in blocks]
        import bisect
        start, stop = ts[0] - ts[0] % 3600 + 3600, ts[-1] - ts[-1] % 3600
        bounds = []
        for t in range(start, stop + 1, 3600):
            k = bisect.bisect_left(ts, t) - 1
            bounds.append((t, blocks[k], ts[k], blocks[k] + 1, ts[k + 1] if k + 1 < len(ts) else ts[k] + 12))
        by_month = defaultdict(list)
        for b in bounds:
            by_month[month_key(b[0])].append(b)
        months = sorted(by_month)
        for i, m in enumerate(months):
            rows = by_month[m] + (by_month[months[i + 1]][:1] if i + 1 < len(months) else [])
            store.write(pa.table({"boundary_utc": pa.array([r[0] for r in rows], pa.timestamp("s", tz="UTC")),
                                  "boundary_unix": [r[0] for r in rows], "last_block_before": [r[1] for r in rows],
                                  "last_block_timestamp": [r[2] for r in rows],
                                  "first_block_at_or_after": [r[3] for r in rows],
                                  "first_block_timestamp": [r[4] for r in rows],
                                  "blocks_since_previous_boundary": pa.array([None] * len(rows), pa.int64())},
                                 schema=R01_SCHEMA), store.partition(R01, month=m), name="R01", params={})
        market = {"market": self.market, "label": "sim", "design_role": "replication", "comet": self.comet,
                  "symbol": "cSIMv3", "configurator": addr("configurator"), "base_token": self.base,
                  "base_symbol": "USDC", "base_decimals": 6, "base_scale": "1000000",
                  "deploy_block": self.deploy_block, "end_block": blocks[-1]}
        store.write(pa.Table.from_pylist([market], schema=MARKET_SCHEMA), store.file(*MARKETS_FILE), name="markets",
                    params={})
        store.write(ASSET_SCHEMA.empty_table(), store.file(*ASSETS_FILE), name="assets", params={})
        for m in months:
            ev = [r for r in self.r06 if month_key(self.block_ts[r["block_number"]]) == m]
            store.write(pa.Table.from_pylist([{f.name: _cell(r.get(f.name), f.type) for f in R06_SCHEMA} for r in ev],
                                             schema=R06_SCHEMA),
                        store.partition(R06, market=self.market, month=m), name="R06", params={})
            cfg = [r for r in self.r06_config if month_key(self.block_ts[r["block_number"]]) == m]
            store.write(pa.Table.from_pylist([{f.name: _cell(r.get(f.name), f.type) for f in R06_CONFIG_SCHEMA}
                                              for r in cfg], schema=R06_CONFIG_SCHEMA),
                        store.partition(R06_CONFIG, market=self.market, month=m), name="R06_config", params={})
            st = [r for r in self.r07 if month_key(r["snapshot_utc"]) == m]
            store.write(pa.Table.from_pylist([{f.name: _cell(r.get(f.name), f.type) for f in R07_SCHEMA} for r in st],
                                             schema=R07_SCHEMA), store.partition(R07, month=m), name="R07", params={})
            coll = [{"market": self.market, "snapshot_utc": r["snapshot_utc"], "block_number": r["block_number"],
                     "asset": self.collateral, "symbol": "WETH", "listed": True, "offset": 0,
                     "liquidation_factor": str(LIQUIDATION_FACTOR)} for r in st]
            store.write(pa.Table.from_pylist([{f.name: _cell(r.get(f.name), f.type) for f in R07C_SCHEMA}
                                              for r in coll], schema=R07C_SCHEMA),
                        store.partition(R07_COLLATERAL, month=m), name="R07_collateral", params={})
            meta = [r for r in self.r13 if month_key(self.block_ts[r["block_number"]]) == m]
            store.write(pa.table({"transaction_hash": [r["transaction_hash"] for r in meta],
                                  "from_address": [r["from_address"] for r in meta],
                                  "to_address": [r["to_address"] for r in meta],
                                  "block_number": [r["block_number"] for r in meta],
                                  "block_timestamp": pa.array([self.block_ts[r["block_number"]] for r in meta],
                                                              pa.timestamp("s", tz="UTC"))}),
                        store.partition(R13, month=m), name="R13", params={})

    def supply_principals(self):
        return {a: p for a, p in self.p.items() if p > 0}


def _cell(value, typ):
    if value is None:
        return None
    if pa.types.is_integer(typ):
        return int(value)
    if pa.types.is_timestamp(typ):
        return int(value)
    if pa.types.is_string(typ) and not isinstance(value, str):
        return str(value)
    return value
