from ch1runs.reserveconfig import decode_reserve_configuration, encode_reserve_configuration


def test_round_trip_typical_stablecoin():
    values = dict(
        ltv_bps=7500, liquidation_threshold_bps=7800, liquidation_bonus_bps=10450, decimals=6,
        is_active=True, is_frozen=False, borrowing_enabled=True, is_paused=False, flashloan_enabled=True,
        reserve_factor_bps=1000, borrow_cap_tokens=1_380_000_000, supply_cap_tokens=1_760_000_000,
        liquidation_protocol_fee_bps=1000, debt_ceiling_cents=0, virtual_accounting_enabled=True,
    )
    decoded = decode_reserve_configuration(encode_reserve_configuration(**values))
    for k, v in values.items():
        assert decoded[k] == v, k
    assert decoded["stable_borrowing_enabled"] is False


def test_bit_positions_match_solidity_masks():
    # Spot checks against ReserveConfiguration.sol: frozen is bit 57, supply cap starts at bit 116.
    assert decode_reserve_configuration(1 << 57)["is_frozen"] is True
    assert decode_reserve_configuration(5 << 116)["supply_cap_tokens"] == 5
    assert decode_reserve_configuration(1 << 252)["virtual_accounting_enabled"] is True
