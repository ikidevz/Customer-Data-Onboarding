"""The defect plan: seeded, per-key decisions so a file renders identically every time (section 7.5)."""

from __future__ import annotations

import json
import random
from collections import Counter
from typing import Any

from src.simulation import provider as prov
from src.simulation.variants import UNIT_VARIANTS


class DefectPlan:
    def __init__(self, tenant: str, seed: int, enabled: bool, truth: dict[str, Any]):
        self.tenant, self.seed, self.enabled = tenant, seed, enabled
        self.ledger: list[dict[str, Any]] = []
        self.canaries: list[dict[str, Any]] = []
        self._tally: Counter[str] = Counter()
        self._file: str | None = None
        self.truth_name = {r["supplier_id"]: r["name"] for r in truth["supplier"].iter_rows(named=True)}
        self.supplier = {r["supplier_id"]: r for r in truth["supplier"].iter_rows(named=True)}
        self.variants: dict[str, list[str]] = {}
        for r in truth["supplier_variant"].sort(["supplier_id", "rank"]).iter_rows(named=True):
            self.variants.setdefault(r["supplier_id"], []).append(r["variant"])
        self._canary_n = 0
        self._notes: dict[str, str] = {}

    # ---- deterministic per-key randomness ------------------------------------------------------
    def pick(self, key: str, aspect: str) -> random.Random:
        return random.Random(f"{self.seed}:{self.tenant}:{aspect}:{key}")

    # ---- ledger -----------------------------------------------------------------------------------
    def begin_file(self, name: str) -> None:
        self._file, self._tally = name, Counter()

    def tally(self, defect: str, n: int = 1) -> None:
        if self.enabled:
            self._tally[defect] += n

    def end_file(self) -> None:
        for defect, n in sorted(self._tally.items()):
            self.log(defect, self._file or "", "file", "recoverable", {"count": n}, "handled downstream")
        self._file = None

    def log(
        self, defect: str, file_name: str, row_ref: str, kind: str, truth: dict[str, Any] | None, expected: str
    ) -> None:
        if not self.enabled:
            return
        self.ledger.append(
            {
                "ledger_id": len(self.ledger) + 1,
                "defect_id": defect,
                "tenant": self.tenant,
                "file_name": file_name,
                "row_ref": row_ref,
                "kind": kind,
                "truth_contribution": json.dumps(truth or {}),
                "expected_outcome": expected,
            }
        )

    # ---- value-level defects ------------------------------------------------------------------------
    def supplier_name(self, supplier_id: str, key: str) -> str:
        names = self.variants.get(supplier_id, [self.truth_name[supplier_id]])
        if not self.enabled or len(names) == 1:
            return str(names[0])
        r = self.pick(key, "supvar")
        chosen = names[0] if r.random() < 0.55 else r.choice(names[1:])
        self.tally("C-D10")
        return str(chosen)

    def unit(self, canonical: str, key: str) -> str:
        if not self.enabled:
            return canonical
        self.tally("C-D18")
        return self.pick(key, "unit").choice(UNIT_VARIANTS[canonical])

    def po_note(
        self, po_number: str, base_note: str, requested_by: str, supplier_id: str, *, ascii_only: bool = False
    ) -> str:
        """C-D14 PII in free text (5%), canaries (0.2%), C-D15 hostile strings (1%). Computed once per PO."""
        if not self.enabled:
            return base_note
        if po_number in self._notes:
            return self._notes[po_number]
        r = self.pick(po_number, "note")
        x = r.random()
        note = base_note
        sup = self.supplier[supplier_id]
        if x < 0.002:
            self._canary_n += 1
            n = self._canary_n
            if r.random() < 0.5:
                value = f"CANARY-E-{n:04d}@example.test"
                note, kind = f"Send the receipt to {value}", "email"
            else:
                value = f"0999-777-{n:04d}"
                note, kind = f"Call {sup['contact_name']} at {value} to confirm delivery", "phone"
            self.canaries.append(
                {
                    "canary_id": f"CANARY-{kind[0].upper()}-{n:04d}",
                    "kind": kind,
                    "value": value,
                    "tenant": self.tenant,
                    "ref": po_number,
                }
            )
            self.log("C-D14", "", po_number, "recoverable", {"canary": value}, "masked; canary absent downstream")
        elif x < 0.05:
            tpl = r.choice(prov.PII_NOTES)
            note = tpl.format(name=sup["contact_name"], phone=sup["phone"], email=sup["email"])
            self.tally("C-D14")
        elif r.random() < 0.01:
            note = r.choice(prov.HOSTILE_ASCII if ascii_only else prov.HOSTILE)
            self.tally("C-D15")
        self._notes[po_number] = note
        return note

    def null_token(self, value: str, key: str, column: str) -> str:
        """C-D11 for optional text columns of the CSV tenant: 20% blank, 5% N/A, 3% '-'."""
        if not self.enabled:
            return value
        x = self.pick(key, f"null:{column}").random()
        if x < 0.20:
            self.tally("C-D11")
            return ""
        if x < 0.25:
            self.tally("C-D11")
            return "N/A"
        if x < 0.28:
            self.tally("C-D11")
            return "-"
        return value

    def mojibake(self, text: str, key: str) -> str:
        """C-D06: 2% of text cells that contain non-ASCII characters are already garbled."""
        if self.enabled and any(ord(c) > 127 for c in text) and self.pick(key, "moji").random() < 0.02:
            self.tally("C-D06")
            return text.encode("utf-8").decode("cp1252", errors="replace")
        return text
