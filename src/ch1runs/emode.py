"""E-mode categories of the Aave-family markets over time (chunk 9), from R04.

A borrower in an e-mode category values the category's collateral at the category's liquidation threshold
instead of the reserve's own. Which assets count as a category's collateral changed with Aave v3.2:

* up to v3.2 (SparkLend throughout, as it never took v3.2), an asset belongs to one category, set in its reserve
  configuration (R05 `emode_category_legacy`, changed by EModeAssetCategoryChanged), and counts as collateral
  of that category;
* from v3.2 (Aave Core and Aave Prime, block 20,920,979 on 8 October 2024), each category keeps a bitmap of the
  assets that count as its collateral (AssetCollateralInEModeChanged). The upgrade set the bitmaps of the
  categories it carried over with such events, so the bitmap era of a market starts with its first one.

A category's liquidation threshold is EModeCategoryAdded's, which the configurator emits on every change of the
category. From 2026 Aave lists assets (Pendle principal tokens) whose reserve threshold is zero and that count
as collateral only through a category: the threshold that applies is the category's whenever the asset is its
collateral, else the reserve's (a reserve threshold of zero then means the asset backs nothing).
"""

from __future__ import annotations

import bisect
from collections import defaultdict

import pyarrow as pa
import pyarrow.compute as pc

R04 = "raw/R04_lending_config_logs"
_EVENTS = ("EModeCategoryAdded", "AssetCollateralInEModeChanged", "EModeAssetCategoryChanged")


class EModes:
    """One market's e-mode categories: thresholds and collateral sets at the end of any block."""

    def __init__(self, store, market: str):
        self.market = market
        self._lt: dict[int, tuple[list[tuple[int, int]], list[int]]] = {}
        self._coll: dict[tuple[int, str], tuple[list[tuple[int, int]], list[bool]]] = {}
        self._legacy: dict[str, tuple[list[tuple[int, int]], list[int]]] = {}
        self.bitmap_from: int | None = None
        self.labels: dict[int, str] = {}
        paths = sorted((store.root / R04 / f"market={market}").glob("month=*/part-0.parquet"))
        tabs = [store.read(p, columns=["block_number", "log_index", "event", "asset", "category_id", "parameter",
                                       "new_value"]) for p in paths]
        tabs = [t.filter(pc.is_in(t["event"], pa.array(_EVENTS))) for t in tabs]
        rows = sorted((r for t in tabs for r in t.to_pylist()), key=lambda r: (r["block_number"], r["log_index"]))
        lt: dict[int, tuple[list, list]] = defaultdict(lambda: ([], []))
        coll: dict[tuple[int, str], tuple[list, list]] = defaultdict(lambda: ([], []))
        legacy: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
        for r in rows:
            at = (int(r["block_number"]), int(r["log_index"]))
            if r["event"] == "EModeCategoryAdded":
                cat = int(r["category_id"])
                if r["parameter"] == "liquidation_threshold":
                    lt[cat][0].append(at)
                    lt[cat][1].append(int(r["new_value"]))
                elif r["parameter"] == "label":
                    self.labels[cat] = r["new_value"]
            elif r["event"] == "AssetCollateralInEModeChanged":
                key = (int(r["category_id"]), r["asset"].lower())
                coll[key][0].append(at)
                coll[key][1].append(str(r["new_value"]).lower() == "true")
                if self.bitmap_from is None:
                    self.bitmap_from = at[0]
            elif r["event"] == "EModeAssetCategoryChanged" and r["asset"]:
                legacy[r["asset"].lower()][0].append(at)
                legacy[r["asset"].lower()][1].append(int(r["new_value"] or 0))
        self._lt, self._coll, self._legacy = dict(lt), dict(coll), dict(legacy)

    @staticmethod
    def _at(history: tuple[list[tuple[int, int]], list], block: int, default):
        k = bisect.bisect_right(history[0], (block, 1 << 62)) - 1
        return history[1][k] if k >= 0 else default

    def category_lt(self, category: int, block: int) -> int:
        """The category's liquidation threshold (bps) at the end of `block`; 0 if it does not exist yet."""
        h = self._lt.get(int(category))
        return self._at(h, block, 0) if h else 0

    def legacy_category(self, asset: str, block: int, default: int = 0) -> int:
        """The asset's own category before v3.2 (EModeAssetCategoryChanged), at the end of `block`; `default`
        (R05's `emode_category_legacy`, where it is read) for an asset whose category never changed by event."""
        h = self._legacy.get(asset.lower())
        return self._at(h, block, default) if h else default

    def bitmap_era(self, block: int) -> bool:
        return self.bitmap_from is not None and block >= self.bitmap_from

    def is_collateral(self, category: int, asset: str, block: int, legacy: int | None = None) -> bool:
        """Whether `asset` counts as collateral of `category` at the end of `block`. Before the market's bitmap
        era, membership is the asset's own category: `legacy` (from R05, at the hour) if given, else the events."""
        if not category:
            return False
        if self.bitmap_era(block):
            h = self._coll.get((int(category), asset.lower()))
            return bool(self._at(h, block, False)) if h else False
        own = legacy if legacy is not None else self.legacy_category(asset, block)
        return int(own) == int(category)

    def threshold(self, category: int, asset: str, block: int, reserve_lt: int, legacy: int | None = None) -> int:
        """The liquidation threshold (bps) that applies to `asset` as collateral of a borrower in `category`."""
        if category and self.is_collateral(category, asset, block, legacy):
            lt = self.category_lt(category, block)
            if lt:
                return lt
        return int(reserve_lt or 0)

    def collateral_spans(self) -> dict[str, list[tuple[int, int | None, int]]]:
        """Bitmap era only: for each asset, the block spans in which some category counts it as collateral, as
        (from block, to block or None, category); the thresholds are read with `category_lt`."""
        out: dict[str, list] = defaultdict(list)
        for (cat, asset), (ats, values) in self._coll.items():
            start = None
            for (block, _log), on in zip(ats, values, strict=True):
                if on and start is None:
                    start = block
                elif not on and start is not None:
                    out[asset].append((start, block, cat))
                    start = None
            if start is not None:
                out[asset].append((start, None, cat))
        return dict(out)
