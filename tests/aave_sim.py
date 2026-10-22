"""A model of Aave v3's token and pool contracts for the ledger tests (chunk 7).

It runs actions forward, as the contracts do (the pool computes the scaled amount from the user's amount, the
token updates the scaled balance and emits its events, the pool emits its own event), and writes what the
pipeline would have stored: R01, the registry, R02, R03, R04 (token upgrades), R05's scaled totals and R13.
The ledger works backwards from the events, so a test compares its balances with the true ones here.

Rounding follows the contract sources read on 22 Oct 2026: half up up to v3.4 (WadRayMath.rayMul/rayDiv), and
from v3.5 TokenMath (aToken shares rounded down on mint and up on burn and transfer, debt shares up on mint
and down on burn; balances rounded down for aTokens and up for debt). GHO's variable debt token follows
gho-core's GhoVariableDebtToken (discount on accrued interest).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
from collections import defaultdict

import pyarrow as pa

from ch1runs.decode import R02, R02_SCHEMA, R03, R03_SCHEMA, R04, R04_SCHEMA
from ch1runs.ledger import GHO
from ch1runs.state import TABLE as R05
from ch1runs.timeindex import SCHEMA as R01_SCHEMA
from ch1runs.timeindex import TABLE as R01
from ch1runs.tx_meta import R13
from ch1runs.util import ZERO_ADDRESS, month_key

RAY = 10**27
MAX = 2**256 - 1


def mul_half(a, b):
    return (a * b + RAY // 2) // RAY


def div_half(a, b):
    return (a * RAY + b // 2) // b


def mul_floor(a, b):
    return a * b // RAY


def mul_ceil(a, b):
    return -((-a * b) // RAY)


def div_floor(a, b):
    return a * RAY // b


def div_ceil(a, b):
    return -((-a * RAY) // b)


def _cell(value, typ):
    if value is None:
        return None
    if pa.types.is_integer(typ):
        return int(value)
    if pa.types.is_string(typ) and not isinstance(value, str):
        return str(value).lower() if isinstance(value, bool) else str(value)
    return value


def addr(tag: str) -> str:
    return "0x" + hashlib.sha256(tag.encode()).hexdigest()[:40]


class Token:
    def __init__(self, sim, address, kind, reserve, gho=False):
        self.sim, self.address, self.kind, self.reserve, self.gho = sim, address, kind, reserve, gho
        self.S = defaultdict(int)
        self.J = defaultdict(int)
        self.pct = defaultdict(int)  # GHO discount, in basis points
        self.v35 = False
        self.gho_full = False  # GHO from AIP 308 (upgrade_gho): a full repayment burns the whole balance

    # balances
    def bal(self, s, i):
        if not self.v35:
            return mul_half(s, i)
        return mul_ceil(s, i) if self.kind == "vdebt" else mul_floor(s, i)

    def balance_of(self, user, i):
        return self.bal(self.S[user], i) if self.S[user] else 0

    # half up (v3.0 to v3.4) -------------------------------------------------------
    def _gho_increase(self, user, i):
        s = self.S[user]
        bi = mul_half(s, i) - mul_half(s, self.J[user])
        disc_scaled = 0
        if bi and self.pct[user]:
            discount = (bi * self.pct[user] + 5000) // 10000  # PercentageMath.percentMul, half up
            disc_scaled = div_half(discount, i)
            bi -= discount
        return bi, disc_scaled

    def _accrue_gho(self, user, i):
        out = self._gho_increase(user, i)
        self.J[user] = i
        return out

    def mint_half(self, caller, on_behalf_of, amount, i):
        s = div_half(amount, i)
        assert s
        if self.gho:
            bi, disc = self._accrue_gho(on_behalf_of, i)
            self.S[on_behalf_of] += s - disc
        else:
            old = self.S[on_behalf_of]
            bi = mul_half(old, i) - mul_half(old, self.J[on_behalf_of])
            self.J[on_behalf_of] = i
            self.S[on_behalf_of] += s
        self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=on_behalf_of, value=amount + bi)
        self.sim.token_event(self, "Mint", caller=caller, on_behalf_of=on_behalf_of, value=amount + bi,
                             balance_increase=bi, index=i)

    def burn_half(self, user, target, amount, i):
        s = div_half(amount, i)
        assert s
        if self.gho:
            before = mul_half(self.S[user], i)
            if self.pct[user] and i != self.J[user]:
                inc = before - mul_half(self.S[user], self.J[user])
                before -= (inc * self.pct[user] + 5000) // 10000
            prev = self.S[user]
            _bi, disc = self._gho_increase(user, i)
            # Before AIP 308 a repayment of the whole debt burnt rayDiv(amount) plus the discount, which can
            # leave a unit, or exceed the balance (then the burn underflows and the repayment reverts).
            new = 0 if self.gho_full and amount == before else prev - s - disc
            assert new >= 0
            bi, disc = self._accrue_gho(user, i)
            self.S[user] = new
        else:
            old = self.S[user]
            bi = mul_half(old, i) - mul_half(old, self.J[user])
            self.J[user] = i
            self.S[user] -= s
        assert self.S[user] >= 0
        if bi > amount:
            self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=user, value=bi - amount)
            self.sim.token_event(self, "Mint", caller=user, on_behalf_of=user, value=bi - amount, balance_increase=bi,
                                 index=i)
        else:
            self.sim.token_event(self, "Transfer", from_address=user, to_address=ZERO_ADDRESS, value=amount - bi)
            self.sim.token_event(self, "Burn", from_address=user, target=target, value=amount - bi,
                                 balance_increase=bi, index=i)

    def rebalance_gho(self, user, i, pct):
        """GhoVariableDebtToken.rebalanceUserDiscountPercent (and updateDiscountDistribution): accrue, burn the
        discount, set the new percent, emit a Mint of the balance increase."""
        bi, disc = self._accrue_gho(user, i)
        self.S[user] -= disc
        self.pct[user] = pct
        self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=user, value=bi)
        self.sim.token_event(self, "Mint", caller=ZERO_ADDRESS, on_behalf_of=user, value=bi, balance_increase=bi,
                             index=i)

    # v3.5 -------------------------------------------------------------------------
    def mint_v35(self, caller, on_behalf_of, s, i):
        assert s
        old = self.S[on_behalf_of]
        nxt = self.bal(old + s, i)
        prev = self.bal(old, self.J[on_behalf_of])
        bi = self.bal(old, i) - prev
        self.J[on_behalf_of] = i
        self.S[on_behalf_of] += s
        self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=on_behalf_of, value=nxt - prev)
        self.sim.token_event(self, "Mint", caller=caller, on_behalf_of=on_behalf_of, value=nxt - prev,
                             balance_increase=bi, index=i)

    def burn_v35(self, user, target, s, i):
        assert s
        old = self.S[user]
        nxt = self.bal(old - s, i)
        prev = self.bal(old, self.J[user])
        bi = self.bal(old, i) - prev
        self.J[user] = i
        self.S[user] -= s
        assert self.S[user] >= 0
        if nxt > prev:
            self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=user, value=nxt - prev)
            self.sim.token_event(self, "Mint", caller=user, on_behalf_of=user, value=nxt - prev, balance_increase=bi,
                                 index=i)
        else:
            self.sim.token_event(self, "Transfer", from_address=user, to_address=ZERO_ADDRESS, value=prev - nxt)
            self.sim.token_event(self, "Burn", from_address=user, target=target, value=prev - nxt,
                                 balance_increase=bi, index=i)

    # transfers (aTokens) ------------------------------------------------------------
    def transfer(self, sender, frm, to, amount, i, scaled=None):
        if scaled is None:
            scaled = div_ceil(amount, i) if self.v35 else div_half(amount, i)
        sb, rb = self.S[frm], self.S[to]
        s_inc = self.bal(sb, i) - self.bal(sb, self.J[frm])
        r_inc = self.bal(rb, i) - self.bal(rb, self.J[to])
        self.J[frm] = i
        self.J[to] = i
        self.S[frm] -= scaled
        self.S[to] += scaled
        assert self.S[frm] >= 0
        if s_inc > 0:
            self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=frm, value=s_inc)
            self.sim.token_event(self, "Mint", caller=sender, on_behalf_of=frm, value=s_inc, balance_increase=s_inc,
                                 index=i)
        if frm != to and r_inc > 0:
            self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=to, value=r_inc)
            self.sim.token_event(self, "Mint", caller=sender, on_behalf_of=to, value=r_inc, balance_increase=r_inc,
                                 index=i)
        self.sim.token_event(self, "Transfer", from_address=frm, to_address=to, value=amount)
        self.sim.token_event(self, "BalanceTransfer", from_address=frm, to_address=to, value=scaled, index=i)

    def total(self):
        return sum(self.S.values())


class StableToken:
    """StableDebtToken (v3.0 to v3.1): a stored principal per user, accruing at the user's own rate."""

    def __init__(self, sim, address, reserve):
        self.sim, self.address, self.kind, self.reserve = sim, address, "sdebt", reserve
        self.P = defaultdict(int)
        self.S = self.P

    def _increase(self, user, growth):
        old = self.P[user]
        return old, old + (old * growth if old else 0), (old * growth if old else 0)

    def mint(self, user, on_behalf_of, amount, growth=0):
        _old, current, bi = self._increase(on_behalf_of, growth)
        self.P[on_behalf_of] = current + amount
        self.sim.token_event(self, "Transfer", from_address=ZERO_ADDRESS, to_address=on_behalf_of, value=amount + bi)
        self.sim.token_event(self, "Mint", user=user, on_behalf_of=on_behalf_of, amount=amount + bi,
                             current_balance=current, balance_increase=bi, new_rate=0, avg_stable_rate=0,
                             new_total_supply=0)

    def burn(self, user, amount, growth=0):
        _old, current, bi = self._increase(user, growth)
        self.P[user] = current - amount
        if bi > amount:
            self.sim.token_event(self, "Mint", user=user, on_behalf_of=user, amount=bi - amount, current_balance=current,
                                 balance_increase=bi, new_rate=0, avg_stable_rate=0, new_total_supply=0)
        else:
            self.sim.token_event(self, "Burn", from_address=user, amount=amount - bi, current_balance=current,
                                 balance_increase=bi, avg_stable_rate=0, new_total_supply=0)

    def total(self):
        return sum(self.P.values())


class Reserve:
    def __init__(self, sim, asset, symbol, gho=False):
        self.asset, self.symbol = asset, symbol
        self.a = Token(sim, addr(f"a-{symbol}-{sim.market}"), "atoken", asset)
        self.v = Token(sim, addr(f"v-{symbol}-{sim.market}"), "vdebt", asset, gho=gho)
        self.s = StableToken(sim, addr(f"s-{symbol}-{sim.market}"), asset)
        self.li = RAY      # liquidity index
        self.bi = RAY      # variable borrow index
        self.listed_block = sim.block


class AaveSim:
    def __init__(self, market="aave_core", start=dt.datetime(2023, 9, 28, tzinfo=dt.UTC), first_block=18_200_000):
        self.market = market
        self.pool = addr(f"pool-{market}")
        self.treasury = addr(f"treasury-{market}")
        self.gateway = addr(f"gateway-{market}")
        self.block = first_block
        self.ts = int(start.timestamp())
        self.block_ts = {self.block: self.ts}
        self.reserves: dict[str, Reserve] = {}
        self.r02, self.r03, self.r04, self.r13 = [], [], [], []
        self.log_index = 0
        self.tx = None
        self.tx_n = 0
        self.last_tx_block = first_block
        self.history = []  # (block, {token: scaled total}) after each transaction

    # ------------------------------------------------------------ chain
    def next_block(self, blocks=1):
        for _ in range(blocks):
            self.block += 1
            self.ts += 12
            self.block_ts[self.block] = self.ts
        self.log_index = 0

    def advance(self, hours: float):
        self.next_block(int(hours * 300))

    def _record(self):
        totals = {t.address: t.total() for r in self.reserves.values() for t in (r.a, r.v)}
        self.history.append((self.last_tx_block, totals))

    def begin(self, sender, to=None):
        self._record()
        self.last_tx_block = self.block
        self.tx_n += 1
        self.tx = "0x" + hashlib.sha256(f"{self.market}-{self.tx_n}".encode()).hexdigest()
        self.r13.append({"transaction_hash": self.tx, "from_address": sender, "to_address": to or self.pool,
                         "block_number": self.block})
        return self

    def _base(self, contract, event):
        row = {"market": self.market, "block_number": self.block, "hour_utc": self.ts - self.ts % 3600,
               "transaction_hash": self.tx, "transaction_index": self.tx_n % 100, "log_index": self.log_index,
               "contract": contract, "event": event}
        self.log_index += 1
        return row

    def token_event(self, token: Token, event, **values):
        row = self._base(token.address, event)
        row.update({"token_type": token.kind, "reserve": token.reserve})
        row.update({k: (str(v) if isinstance(v, int) else v) for k, v in values.items()})
        row["args_json"] = json.dumps({k: str(v) for k, v in values.items()})
        self.r03.append(row)

    def pool_event(self, event, **values):
        row = self._base(self.pool, event)
        row.update({k: (str(v) if isinstance(v, int) and not isinstance(v, bool) else v) for k, v in values.items()})
        row["args_json"] = json.dumps({k: str(v) for k, v in values.items()})
        self.r02.append(row)

    # ------------------------------------------------------------ reserves
    def list_reserve(self, symbol, gho=False) -> Reserve:
        asset = GHO if gho else addr(f"asset-{symbol}")
        r = Reserve(self, asset, symbol, gho=gho)
        self.reserves[symbol] = r
        return r

    def accrue(self, symbol, liquidity_factor=1.0001, borrow_factor=1.0002):
        r = self.reserves[symbol]
        r.li = int(r.li * liquidity_factor) + 7
        r.bi = int(r.bi * borrow_factor) + 13

    def upgrade(self, rounding: str, kinds=("atoken", "vdebt")):
        """A governance payload upgrading every token of `kinds` to an implementation with this rounding."""
        impl = addr(f"impl-{rounding}-{self.tx_n}")
        self.begin(addr("governance"), addr("executor"))
        for r in self.reserves.values():
            for t in (r.a, r.v):
                if t.kind in kinds and not t.gho:
                    t.v35 = rounding == "v3.5"
                    row = self._base(t.address, "Upgraded")
                    row.update({"contract_role": t.kind, "asset": None, "category_id": None, "parameter": "implementation",
                                "old_value": None, "new_value": impl, "args_json": "{}"})
                    self.r04.append(row)

    def upgrade_gho(self):
        """AIP 308 (1 September 2023): GHO's debt token upgraded, so that a full repayment burns the whole
        balance."""
        impl = addr(f"impl-gho-{self.tx_n}")
        self.begin(addr("governance"), addr("executor"))
        for r in self.reserves.values():
            if r.v.gho:
                r.v.gho_full = True
                row = self._base(r.v.address, "Upgraded")
                row.update({"contract_role": "vdebt", "asset": None, "category_id": None, "parameter": "implementation",
                            "old_value": None, "new_value": impl, "args_json": "{}"})
                self.r04.append(row)

    # ------------------------------------------------------------ pool actions
    def _reserve_data(self, r):
        self.pool_event("ReserveDataUpdated", reserve=r.asset, liquidity_index=r.li, variable_borrow_index=r.bi)

    def supply(self, user, symbol, amount, on_behalf_of=None, *, in_tx=False):
        r = self.reserves[symbol]
        on_behalf_of = on_behalf_of or user
        if not in_tx:
            self.begin(user)
        self._reserve_data(r)
        if r.a.v35:
            r.a.mint_v35(user, on_behalf_of, div_floor(amount, r.li), r.li)
        else:
            r.a.mint_half(user, on_behalf_of, amount, r.li)
        self.pool_event("Supply", reserve=r.asset, user=user, on_behalf_of=on_behalf_of, amount=amount,
                        referral_code=0)

    def withdraw(self, user, symbol, amount, to=None, *, in_tx=False):
        r = self.reserves[symbol]
        to = to or user
        if not in_tx:
            self.begin(user)
        self._reserve_data(r)
        if r.a.v35:
            if amount == MAX:
                s = r.a.S[user]
                amount = mul_floor(s, r.li)
            else:
                s = div_ceil(amount, r.li)
            r.a.burn_v35(user, to, s, r.li)
        else:
            if amount == MAX:
                amount = r.a.balance_of(user, r.li)
            r.a.burn_half(user, to, amount, r.li)
        self.pool_event("Withdraw", reserve=r.asset, user=user, to_address=to, amount=amount)
        return amount

    def transfer(self, frm, to, symbol, amount, *, sender=None, in_tx=False):
        r = self.reserves[symbol]
        if not in_tx:
            self.begin(sender or frm, r.a.address)
        r.a.transfer(sender or frm, frm, to, amount, r.li)

    def borrow(self, user, symbol, amount, on_behalf_of=None):
        r = self.reserves[symbol]
        on_behalf_of = on_behalf_of or user
        self.begin(user)
        self._reserve_data(r)
        if r.v.v35:
            r.v.mint_v35(user, on_behalf_of, div_ceil(amount, r.bi), r.bi)
        else:
            r.v.mint_half(user, on_behalf_of, amount, r.bi)
        self.pool_event("Borrow", reserve=r.asset, user=user, on_behalf_of=on_behalf_of, amount=amount,
                        interest_rate_mode=2, borrow_rate=0, referral_code=0)

    def repay(self, user, symbol, amount, on_behalf_of=None, use_atokens=False):
        r = self.reserves[symbol]
        on_behalf_of = on_behalf_of or user
        self.begin(user)
        self._reserve_data(r)
        debt = r.v.balance_of(on_behalf_of, r.bi)
        if r.v.gho and r.v.pct[on_behalf_of] and r.bi != r.v.J[on_behalf_of]:
            inc = debt - mul_half(r.v.S[on_behalf_of], r.v.J[on_behalf_of])
            debt -= (inc * r.v.pct[on_behalf_of] + 5000) // 10000
        pay = min(amount, debt)
        if r.v.v35:
            r.v.burn_v35(on_behalf_of, ZERO_ADDRESS, div_floor(pay, r.bi), r.bi)
        else:
            r.v.burn_half(on_behalf_of, ZERO_ADDRESS, pay, r.bi)
        if use_atokens:
            if r.a.v35:
                r.a.burn_v35(user, r.a.address, div_ceil(pay, r.li), r.li)
            else:
                r.a.burn_half(user, r.a.address, pay, r.li)
        self.pool_event("Repay", reserve=r.asset, user=on_behalf_of, repayer=user, amount=pay, use_a_tokens=use_atokens)
        return pay

    def liquidate(self, liquidator, collateral, debt, user, debt_to_cover, collateral_amount, fee,
                  receive_atoken=False):
        c, d = self.reserves[collateral], self.reserves[debt]
        self.begin(liquidator)
        self._reserve_data(d)
        if d.v.v35:
            d.v.burn_v35(user, ZERO_ADDRESS, div_floor(debt_to_cover, d.bi), d.bi)
        else:
            d.v.burn_half(user, ZERO_ADDRESS, debt_to_cover, d.bi)
        self._reserve_data(c)
        if receive_atoken:
            c.a.transfer(self.pool, user, liquidator, collateral_amount, c.li)
        elif c.a.v35:
            c.a.burn_v35(user, liquidator, div_ceil(collateral_amount, c.li), c.li)
        else:
            c.a.burn_half(user, liquidator, collateral_amount, c.li)
        if fee:
            c.a.transfer(self.pool, user, self.treasury, fee, c.li)
        self.pool_event("LiquidationCall", collateral_asset=c.asset, debt_asset=d.asset, user=user,
                        debt_to_cover=debt_to_cover, liquidated_collateral_amount=collateral_amount,
                        liquidator=liquidator, receive_a_token=receive_atoken)

    def mint_to_treasury(self, symbol, accrued_scaled):
        r = self.reserves[symbol]
        self.begin(addr("keeper"))
        if r.a.v35:
            amount = mul_floor(accrued_scaled, r.li)
            r.a.mint_v35(self.pool, self.treasury, accrued_scaled, r.li)
        else:
            amount = mul_half(accrued_scaled, r.li)
            r.a.mint_half(self.pool, self.treasury, amount, r.li)
        self.pool_event("MintedToTreasury", reserve=r.asset, amount_minted=amount)

    def gateway_withdraw(self, user, symbol, amount):
        """WrappedTokenGatewayV3.withdrawETH: transferFrom(user -> gateway), then pool.withdraw by the gateway."""
        r = self.reserves[symbol]
        self.begin(user, self.gateway)
        if amount == MAX:
            amount = r.a.balance_of(user, r.li)
        r.a.transfer(self.gateway, user, self.gateway, amount, r.li)
        self.withdraw(self.gateway, symbol, amount, self.gateway, in_tx=True)

    def gateway_deposit(self, user, symbol, amount):
        self.begin(user, self.gateway)
        self.supply(self.gateway, symbol, amount, on_behalf_of=user, in_tx=True)

    def zap_deposit(self, user, symbol, amount, zap):
        """A contract that supplies for itself and passes the aTokens on in the same transaction."""
        r = self.reserves[symbol]
        self.begin(user, zap)
        self.supply(zap, symbol, amount, in_tx=True)
        r.a.transfer(zap, zap, user, r.a.balance_of(zap, r.li), r.li)

    def eliminate_deficit(self, umbrella, symbol, amount):
        r = self.reserves[symbol]
        self.begin(umbrella)
        self._reserve_data(r)
        if r.a.v35:
            r.a.burn_v35(umbrella, r.a.address, div_ceil(amount, r.li), r.li)
        else:
            r.a.burn_half(umbrella, r.a.address, amount, r.li)
        self.pool_event("DeficitCovered", reserve=r.asset, caller=umbrella, amount_covered=amount)

    def stable_borrow(self, user, symbol, amount, growth=0):
        r = self.reserves[symbol]
        self.begin(user)
        r.s.mint(user, user, amount, growth)
        self.pool_event("Borrow", reserve=r.asset, user=user, on_behalf_of=user, amount=amount, interest_rate_mode=1,
                        borrow_rate=0, referral_code=0)

    def stable_repay(self, user, symbol, amount, growth=0):
        r = self.reserves[symbol]
        self.begin(user)
        r.s.burn(user, amount, growth)
        self.pool_event("Repay", reserve=r.asset, user=user, repayer=user, amount=amount, use_a_tokens=False)

    def gho_discount(self, user, symbol, pct):
        r = self.reserves[symbol]
        self.begin(user, r.v.address)
        r.v.rebalance_gho(user, r.bi, pct)

    # ------------------------------------------------------------ what the pipeline would store
    def write(self, store, extra_hours: int = 2):
        """R01 for the simulated days, the registry, R02 to R05 and R13, month by month."""
        self._record()
        self.next_block(300 * extra_hours)
        first, last = min(self.block_ts), max(self.block_ts)
        start = self.block_ts[first] - self.block_ts[first] % 3600 + 3600
        stop = self.block_ts[last] - self.block_ts[last] % 3600
        blocks = sorted(self.block_ts)
        ts = [self.block_ts[b] for b in blocks]
        boundaries = []
        import bisect
        for t in range(start, stop + 1, 3600):
            k = bisect.bisect_left(ts, t) - 1
            b = blocks[k]
            boundaries.append((t, b, ts[k], b + 1, ts[k + 1] if k + 1 < len(ts) else ts[k] + 12))
        by_month = defaultdict(list)
        for row in boundaries:
            by_month[month_key(row[0])].append(row)
        months = sorted(by_month)
        for i, m in enumerate(months):
            rows = by_month[m] + (by_month[months[i + 1]][:1] if i + 1 < len(months) else [])
            tab = pa.table({"boundary_utc": pa.array([r[0] for r in rows], pa.timestamp("s", tz="UTC")),
                            "boundary_unix": [r[0] for r in rows], "last_block_before": [r[1] for r in rows],
                            "last_block_timestamp": [r[2] for r in rows], "first_block_at_or_after": [r[3] for r in rows],
                            "first_block_timestamp": [r[4] for r in rows],
                            "blocks_since_previous_boundary": pa.array([None] * len(rows), pa.int64())},
                           schema=R01_SCHEMA)
            store.write(tab, store.partition(R01, month=m), name="R01_hour_blocks", params={})
        self.boundaries = boundaries
        self._write_registry(store)
        self._write_r05(store, boundaries)
        months_events = sorted({month_key(self.block_ts[r["block_number"]]) for r in self.r02 + self.r03 + self.r04}
                               | set(months))
        for m in months_events:
            def pick(rows, m=m):
                return [r for r in rows if month_key(self.block_ts[r["block_number"]]) == m]
            for table, schema, rows in ((R02, R02_SCHEMA, pick(self.r02)), (R03, R03_SCHEMA, pick(self.r03)),
                                        (R04, R04_SCHEMA, pick(self.r04))):
                tab = pa.Table.from_pylist([{f.name: _cell(r.get(f.name), f.type) for f in schema} for r in rows],
                                           schema=schema)
                store.write(tab, store.partition(table, market=self.market, month=m), name=table.split("/")[-1],
                            params={"source_sha256": "sim"})
            meta = [r for r in self.r13 if month_key(self.block_ts[r["block_number"]]) == m]
            tab = pa.table({"transaction_hash": [r["transaction_hash"] for r in meta],
                            "from_address": [r["from_address"] for r in meta],
                            "to_address": [r["to_address"] for r in meta],
                            "block_timestamp": pa.array([self.block_ts[r["block_number"]] for r in meta],
                                                        pa.timestamp("s", tz="UTC"))})
            path = store.partition(R13, month=m)
            if path.is_file():  # several simulated markets share R13
                old = store.read(path)
                tab = pa.concat_tables([old, tab])
            store.write(tab, path, name="R13_tx_meta", params={})

    def _write_registry(self, store):
        from ch1runs.registry import ADDRESS_SCHEMA, RESERVE_SCHEMA

        a_path, r_path = store.file("registry", "market_addresses.parquet"), store.file("registry", "reserves.parquet")
        addresses = store.read(a_path).to_pylist() if a_path.is_file() else []
        reserves = store.read(r_path).to_pylist() if r_path.is_file() else []
        addresses = [r for r in addresses if r["market"] != self.market]
        reserves = [r for r in reserves if r["market"] != self.market]
        addresses.append({"market": self.market, "role": "pool", "address": self.pool, "reserve": None,
                          "valid_from_block": min(self.block_ts), "source": "config"})
        for r in self.reserves.values():
            for t in (r.a, r.v, r.s):
                addresses.append({"market": self.market, "role": t.kind, "address": t.address, "reserve": r.asset,
                                  "valid_from_block": r.listed_block, "source": "event:ReserveInitialized"})
            reserves.append({"market": self.market, "reserve": r.asset, "symbol": r.symbol, "decimals": 6,
                             "a_token": r.a.address, "a_token_symbol": "a" + r.symbol,
                             "variable_debt_token": r.v.address, "stable_debt_token": r.s.address,
                             "initial_rate_strategy": None, "listed_block": r.listed_block, "listed_tx": None,
                             "dropped_block": None})
        store.write(pa.Table.from_pylist(addresses, schema=ADDRESS_SCHEMA), a_path, name="market_addresses",
                    params={"end_blocks": {}})
        store.write(pa.Table.from_pylist(reserves, schema=RESERVE_SCHEMA), r_path, name="reserves", params={})

    def _write_r05(self, store, boundaries):
        """R05's scaled totals at each boundary T, read at B(T): the true totals after block B(T)."""
        import bisect

        blocks = [b for b, _t in self.history]
        by_month = defaultdict(list)
        for t, b, *_rest in boundaries:
            k = bisect.bisect_right(blocks, b) - 1
            totals = self.history[k][1] if k >= 0 else {}
            for r in self.reserves.values():
                if r.listed_block > b:
                    continue
                by_month[month_key(t)].append({
                    "market": self.market, "reserve": r.asset, "symbol": r.symbol, "snapshot_utc": t, "block_number": b,
                    "a_token": r.a.address, "variable_debt_token": r.v.address,
                    "scaled_a_token_supply": str(totals.get(r.a.address, 0)),
                    "scaled_variable_debt_supply": str(totals.get(r.v.address, 0)), "failed_reads": None})
        schema = pa.schema([("market", pa.string()), ("reserve", pa.string()), ("symbol", pa.string()),
                            ("snapshot_utc", pa.timestamp("s", tz="UTC")), ("block_number", pa.int64()),
                            ("a_token", pa.string()), ("variable_debt_token", pa.string()),
                            ("scaled_a_token_supply", pa.string()), ("scaled_variable_debt_supply", pa.string()),
                            ("failed_reads", pa.string())])
        for m, rows in by_month.items():
            store.write(pa.Table.from_pylist(rows, schema=schema), store.partition(R05, market=self.market, month=m),
                        name="R05_lending_hourly_state", params={})

    def true_balances(self):
        return {(t.address, u): s for r in self.reserves.values() for t in (r.a, r.v, r.s) for u, s in t.S.items()
                if s}


# ---------------------------------------------------------------------------- a random market

def random_market(sim, n_steps=2000, seed=3, users=40, upgrade_at=None, gho=False):
    """Random actions of many kinds, among them gateway and two-hop routed withdrawals, zap deposits,
    liquidations of both kinds, treasury mints, GHO discounts (and AIP 308 a third of the way), and a v3.5
    upgrade at step `upgrade_at`."""
    rng = random.Random(seed)
    syms = ["USDC", "WETH", "DAI", "WBTC"]
    for s in syms:
        sim.list_reserve(s)
    if gho:
        sim.list_reserve("GHO", gho=True)
    people = [addr(f"user{i}") for i in range(users)]
    zap, router2 = addr("zap"), addr("router2")
    for step in range(n_steps):
        if upgrade_at is not None and step == upgrade_at:
            sim.upgrade("v3.5")
        if gho and step == n_steps // 3:
            sim.upgrade_gho()
        sim.next_block(rng.randint(1, 40))
        if step % 25 == 0:
            for s in syms:
                sim.accrue(s, 1 + rng.random() * 3e-4, 1 + rng.random() * 6e-4)
            if gho:
                sim.accrue("GHO", 1.0, 1 + rng.random() * 5e-4)
        u, v = rng.sample(people, 2)
        s = rng.choice(syms)
        r = sim.reserves[s]
        bal = r.a.balance_of(u, r.li)
        debt = r.v.balance_of(u, r.bi)
        x = rng.random()
        amt = rng.randint(1, 10**9) * (10**rng.randint(0, 9))
        try:
            if x < 0.25 or bal < 10**6:
                sim.supply(u, s, amt)
            elif x < 0.40:
                sim.withdraw(u, s, MAX if rng.random() < 0.2 else rng.randint(1, max(1, bal // 2)))
            elif x < 0.52:
                sim.transfer(u, v, s, rng.randint(1, max(1, bal // 3)))
            elif x < 0.58:
                sim.gateway_withdraw(u, s, MAX if rng.random() < 0.3 else rng.randint(1, max(1, bal // 2)))
            elif x < 0.62:
                sim.zap_deposit(u, s, amt, zap)
            elif x < 0.72:
                b = rng.randint(1, max(1, bal // 4))
                sim.borrow(u, s, b)
            elif x < 0.80 and debt:
                sim.repay(u, s, MAX if rng.random() < 0.3 else rng.randint(1, debt), use_atokens=rng.random() < 0.2 and bal > debt)
            elif x < 0.84 and debt and bal > 10:
                c = rng.choice(syms)
                cr = sim.reserves[c]
                cbal = cr.a.balance_of(u, cr.li)
                if cbal > 10:
                    coll = rng.randint(1, cbal // 2)
                    fee = rng.randint(0, max(0, (cbal - coll) // 10))
                    sim.liquidate(v, c, s, u, rng.randint(1, max(1, debt // 2)), coll, fee, receive_atoken=rng.random() < 0.5)
            elif x < 0.86:
                sim.mint_to_treasury(s, rng.randint(1, 10**8))
            elif x < 0.88 and bal > 100:
                # two hops: user -> router2 -> gateway burns
                sim.begin(u, router2)
                amount = rng.randint(1, bal // 2)
                r.a.transfer(router2, u, router2, amount, r.li)
                r.a.transfer(router2, router2, sim.gateway, r.a.balance_of(router2, r.li), r.li)
                sim.withdraw(sim.gateway, s, r.a.balance_of(sim.gateway, r.li), sim.gateway, in_tx=True)
            elif gho and x < 0.95:
                g = sim.reserves["GHO"]
                gd = g.v.balance_of(u, g.bi)
                y = rng.random()
                if y < 0.4:
                    sim.borrow(u, "GHO", rng.randint(10**6, 10**12))
                elif y < 0.6:
                    sim.gho_discount(u, "GHO", rng.choice([0, 500, 1000, 3000]))
                elif gd:
                    sim.repay(u, "GHO", MAX if rng.random() < 0.4 else rng.randint(1, gd))
            else:
                sim.supply(u, s, amt)
        except AssertionError:
            pass  # an action the contract would refuse (amount rounding to zero shares); the sim undid nothing
    return people
