"""The blinding of the analysis until gate G2 (Experimental design v2, "Inference, power and decision rules";
docs/decisions.md, 26 October 2026).

Until the analysis code is registered at G2, every script that puts the outcomes beside the shocks uses a copy of
the shocks moved by a secret whole number of days: every column of D6_shocks, for all pools together, circularly
within the analysis window (the end wraps round to the start), each pool's gaps staying where the data have them
(`panel.blind_shocks`, 27 October 2026: a gap moved with the shocks would show the number). The data keep their
shape: the size and clustering of the shocks, utilisation and outflows are all real. But no shock sits beside the
withdrawals that followed it, so the coefficients come out as noise and nothing about the result can be learnt
before the code is frozen.

* The number is drawn once (`draw`), uniformly among 30 to 153 days: at least 30 so that no episode, which lasts
  days, overlaps its own withdrawals; at most 153 so that the shocks that wrap round, from the window's end to its
  start, stay well away from their own hours too. The days are counted in the hours in which a pool has its
  shocks, so a pool with gaps wraps round fewer hours than the window has: in the pilot, whose first week has no
  shocks (S1 with the shares of seven days before needs a week of data), 176 days rather than 183, which leaves
  the shocks that wrap round 23 days or more from their own hours rather than 30. No moved shock comes nearer
  than 21 days (`CLEAR_DAYS`): the blinded panel refuses a pool with shocks in fewer than 174 days of the window,
  and randomisation inference a blinded panel in which a pool lacks S1 in more than 9 (27 October 2026). Neither
  rule depends on the number. A new number replaces it only with a reason (`redraw=`), which the fingerprint file
  records beside the fingerprint it replaces.
* It is kept in the data folder (`<data>/blinding/s1_shift.json`), outside the repository, and nothing prints it.
* Its fingerprint, the SHA-256 of a random salt and the number, goes into the repository
  (`docs/blinding_fingerprint.txt`), to be committed and e-mailed to the supervisors the day it is drawn. At
  unblinding the number and salt are shown, and anyone can check them against the fingerprint: the number cannot
  have been drawn again until a result looked good. It cannot stop the file being opened; that rests on the
  author's word.
* Unblinding (`panel.load_panel(..., unblind=True)`) needs the git tag of the registered code, `code-g2`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import secrets
import subprocess
from pathlib import Path

MIN_DAYS, MAX_DAYS = 30, 153
CLEAR_DAYS = 21          # no moved shock comes nearer its own hour (panel.blind_shocks, randomisation._shifts)
SECRET = ("blinding", "s1_shift.json")              # in the data folder
FINGERPRINT = ("docs", "blinding_fingerprint.txt")  # in the repository
UNBLIND_TAG = "code-g2"
RULE = (f"every column of D6_shocks moved by a secret whole number of days, uniform among {MIN_DAYS} to {MAX_DAYS}, "
        "for all pools together, circularly within the hours in which each pool has its shocks, its gaps staying "
        "where they are (docs/decisions.md, 26 and 27 October 2026)")


def secret_path(settings) -> Path:
    return Path(settings.data_dir).joinpath(*SECRET)


def fingerprint_path(settings) -> Path:
    return Path(settings.root).joinpath(*FINGERPRINT)


def _digest(salt: str, days: int) -> str:
    return hashlib.sha256(f"ch1runs-blinding|{salt}|{days}".encode()).hexdigest()


def draw(settings, redraw: str | None = None) -> str:
    """Draw the secret number once and write its fingerprint; return the fingerprint (never the number). Drawn
    already: return the fingerprint of the number drawn then, and draw nothing. Where the repository has a
    fingerprint but the data folder no secret (another data folder, or the secret moved away), stop and draw
    nothing, unless `redraw` gives the reason for a new number: the fingerprint file then records the one it
    replaces, and why (decided on 27 October 2026)."""
    path = secret_path(settings)
    if path.is_file():
        return fingerprint(settings)
    old = committed(settings)
    if old and not redraw:
        raise SystemExit("the repository has a fingerprint but this data folder has no secret: is CH1RUNS_DATA_DIR the "
                         "right folder? A new number replaces the old one only with draw(settings, redraw='why')")
    days = MIN_DAYS + secrets.randbelow(MAX_DAYS - MIN_DAYS + 1)
    salt = secrets.token_hex(16)
    drawn = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"shift_days": days, "salt": salt, "drawn_utc": drawn, "rule": RULE}, indent=2))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    digest = _digest(salt, days)
    fp = fingerprint_path(settings)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(f"sha256 {digest}\ndrawn {drawn}\nrule: {RULE}\n"
                  "check at unblinding: sha256 of \"ch1runs-blinding|<salt>|<shift_days>\", both from "
                  "<data>/blinding/s1_shift.json\n"
                  + (f"replaces sha256 {old}: {redraw}\n" if old else ""))
    return digest


def _secret(settings) -> dict:
    path = secret_path(settings)
    if not path.is_file():
        raise SystemExit("the blinding is not drawn yet: run `ch1runs blind` (or notebook 02) first")
    return json.loads(path.read_text())


def fingerprint(settings) -> str:
    """The fingerprint of the drawn number, recomputed from the secret file."""
    s = _secret(settings)
    return _digest(s["salt"], int(s["shift_days"]))


def committed(settings) -> str | None:
    """The fingerprint written in the repository (docs/blinding_fingerprint.txt), if any."""
    fp = fingerprint_path(settings)
    if not fp.is_file():
        return None
    first = fp.read_text().split("\n", 1)[0].split()
    return first[1] if len(first) == 2 and first[0] == "sha256" else None


def check(settings) -> bool:
    """The secret file still matches the fingerprint in the repository."""
    return committed(settings) == fingerprint(settings)


def shift_days(settings) -> int:
    """The secret number of days, for the blinded loader only: do not print it."""
    if not check(settings):
        raise SystemExit("the blinding's secret no longer matches docs/blinding_fingerprint.txt: stop and find out "
                         "why before running anything blinded")
    return int(_secret(settings)["shift_days"])


def may_unblind(settings) -> bool:
    """Gate G2 is passed: the repository has the tag of the registered analysis code."""
    try:
        out = subprocess.run(["git", "-C", str(settings.root), "tag", "--list", UNBLIND_TAG], capture_output=True,
                             text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.stdout.strip() == UNBLIND_TAG
