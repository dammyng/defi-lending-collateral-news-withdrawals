"""Decode Aave v3's reserve configuration bitmap (ReserveConfiguration.sol).

Bit positions are identical in v3.0 (aave/aave-v3-core) and v3.1 onwards
(aave-dao/aave-v3-origin); later versions only stop using some fields
(stable borrowing, e-mode category, unbacked mint cap, debt ceiling), which
then read as zero.
"""

from __future__ import annotations

# name: (first bit, number of bits, unit note)
FIELDS: dict[str, tuple[int, int]] = {
    "ltv_bps": (0, 16),
    "liquidation_threshold_bps": (16, 16),
    "liquidation_bonus_bps": (32, 16),        # 10_000 + bonus, e.g. 10_500 = 5% bonus
    "decimals": (48, 8),
    "is_active": (56, 1),
    "is_frozen": (57, 1),
    "borrowing_enabled": (58, 1),
    "stable_borrowing_enabled": (59, 1),      # removed in v3.2
    "is_paused": (60, 1),
    "borrowable_in_isolation": (61, 1),
    "siloed_borrowing": (62, 1),
    "flashloan_enabled": (63, 1),
    "reserve_factor_bps": (64, 16),
    "borrow_cap_tokens": (80, 36),            # whole tokens; 0 = no cap
    "supply_cap_tokens": (116, 36),           # whole tokens; 0 = no cap
    "liquidation_protocol_fee_bps": (152, 16),
    "emode_category_legacy": (168, 8),        # used up to v3.1
    "unbacked_mint_cap_tokens": (176, 36),
    "debt_ceiling_cents": (212, 40),          # isolation-mode debt ceiling, 2 decimals
    "virtual_accounting_enabled": (252, 1),   # v3.1 onwards
}

BOOL_FIELDS = {name for name, (_start, width) in FIELDS.items() if width == 1}


def decode_reserve_configuration(data: int) -> dict[str, int | bool]:
    out: dict[str, int | bool] = {}
    for name, (start, width) in FIELDS.items():
        value = (data >> start) & ((1 << width) - 1)
        out[name] = bool(value) if name in BOOL_FIELDS else value
    return out


def encode_reserve_configuration(**values: int | bool) -> int:
    """Inverse of decode_reserve_configuration (used by the tests)."""
    data = 0
    for name, value in values.items():
        start, width = FIELDS[name]
        v = int(value)
        if v >= 1 << width:
            raise ValueError(f"{name}={v} does not fit in {width} bits")
        data |= v << start
    return data
