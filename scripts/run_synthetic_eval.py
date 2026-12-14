#!/usr/bin/env python3
"""Evaluate the OCR pipeline against a generated synthetic dataset.

Usage:
    uv run python scripts/run_synthetic_eval.py [--root test-data/synthetic]

Reads <root>/manifest.json, runs analyze_sai per case, scores route matches
against expected routes and field recovery against the fake ground truth,
writes <root>/results.json, and prints aggregate tables. Fake identity values
are never printed — only case ids, routes, and per-field hit/miss keys.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from alpha_bot.config import load_config  # noqa: E402
from alpha_bot.ocr.extract import analyze_sai  # noqa: E402


def norm(key: str, v: str) -> str:
    v = (v or "").strip()
    if key == "school_email":
        return v.lower()
    if key == "student_number":
        return "".join(ch for ch in v if ch.isdigit())
    if key in {"student_name", "program", "school_year_term", "branch"}:
        # Space/punctuation-insensitive: RapidOCR drops spaces ("BSIT,1stYear"),
        # which is cosmetic for admin reading — score information recovery.
        return re.sub(r"[^A-Z0-9]", "", v.upper())
    return " ".join(v.upper().split()).strip(" ,:")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="test-data/synthetic")
    args = parser.parse_args()
    root = Path(args.root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    cfg = load_config()

    results = []
    for case in manifest:
        path = root / case["file"]
        try:
            r = analyze_sai(path, cfg)
            route, reasons, labels = r.route, r.reasons, sorted(r.extracted.labels_found)
            validity, engine, variant, fields = (
                r.validation.validity, r.extracted.engine, r.extracted.variant, r.extracted.fields,
            )
        except Exception as exc:  # keep going; record the failure
            route, reasons, labels, validity, engine, variant, fields = (
                "error", [str(exc)[:120]], [], {}, "?", "?", {},
            )
        expected = set(case["expected_route"].split("|"))
        # Standard outranks assisted: either route passes an assisted/standard
        # expectation (field recovery is scored separately, stricter).
        if expected in ({"standard"}, {"assisted"}):
            expected = {"standard", "assisted"}
        field_ok = {}
        if case.get("identity"):
            for k, want in case["identity"].items():
                field_ok[k] = norm(k, fields.get(k, "")) == norm(k, want)
        rec = {
            "case_id": case["case_id"], "category": case["category"], "transform": case["transform"],
            "expected": case["expected_route"], "route": route, "route_ok": route in expected,
            "reasons": reasons, "labels": labels, "validity": validity,
            "engine": engine, "variant": variant, "field_ok": field_ok,
        }
        results.append(rec)
        print(rec["case_id"], rec["route"], "OK" if rec["route_ok"] else f"EXPECTED {case['expected_route']}",
              "fields:", "".join("1" if v else "0" for v in field_ok.values()) if field_ok else "-", flush=True)

    (root / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    by_cat_route = Counter((r["category"], r["route"]) for r in results)
    route_ok = Counter(r["category"] for r in results if r["route_ok"])
    totals = Counter(r["category"] for r in results)
    print("\n=== ROUTES ===")
    for cat in sorted(totals):
        print(cat, "ok", route_ok[cat], "/", totals[cat],
              dict({k[1]: v for k, v in by_cat_route.items() if k[0] == cat}))

    print("\n=== FIELD RECOVERY (dirty SAI) ===")
    dirty = [r for r in results if r["category"] == "dirty_sai"]
    for field in ["student_name", "student_number", "school_email", "program", "school_year_term", "branch"]:
        ok = sum(1 for r in dirty if r["field_ok"].get(field))
        print(field, f"{ok}/{len(dirty)}")

    print("\n=== PER-TRANSFORM ROUTE OK ===")
    per: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in results:
        per[r["transform"]][1] += 1
        per[r["transform"]][0] += int(r["route_ok"])
    for t in sorted(per):
        print(t, f"{per[t][0]}/{per[t][1]}")

    print("\n=== FAILURES ===")
    for r in results:
        if not r["route_ok"]:
            missing = [k for k, v in r["field_ok"].items() if not v]
            print(r["case_id"], "expected", r["expected"], "got", r["route"],
                  "missing_fields", missing, "reasons", r["reasons"])
    print("EVAL DONE")


if __name__ == "__main__":
    main()
