#!/usr/bin/env python3
"""Kotlin build-report analyzer.

Usage:
    python3 kbr.py <file-or-dir> [<file-or-dir> ...]

Accepts either a Kotlin build report JSON file directly, a directory containing
one or more such files (e.g. `buildjson/native`), or a parent directory (e.g.
`buildjson` itself — all subdirectories with JSON files will be scanned).

For each Kotlin compile/link task in the report, prints:
  * a stage label (STAGE 1 = klib/code gen, STAGE 2 = klibs -> binary,
    JVM-SINGLE = combined frontend+backend in one task)
  * a clean tree of compiler-pipeline metrics: COMPILER_PERFORMANCE and its
    descendants (CODE_ANALYSIS, IR_LINKING, CODE_GENERATION, BACKEND, ...)
  * for each parent metric: the raw direct-entry value (or `-` if absent) and
    the sum-of-direct-children value, side by side, so you can see which
    aggregates are emitted and which must be computed.

Notes on interpretation:
  * Leaf metrics (CODE_ANALYSIS, BACKEND, IR_LINKING, ...) carry their full
    total in the single raw entry.
  * Parent metrics (COMPILATION_ROUND, COMPILER_PERFORMANCE, CODE_GENERATION)
    may be missing a raw entry — sum-of-children is then authoritative.
  * For Kotlin/Native BACKEND, the LLVM pass tree is flattened with dots and
    every pass-manager appears with parent == BACKEND, so the children-sum
    double-counts. Trust the raw BACKEND value.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from collections import defaultdict


# ---------------------------------------------------------------------------
# Stage / task classification
# ---------------------------------------------------------------------------

STAGE1_TASK_CLASSES = (
    "KotlinNativeCompile_Decorated",       # Native klib gen
    "Kotlin2JsCompile_Decorated",          # JS / Wasm klib gen
)
STAGE2_TASK_CLASSES = (
    "KotlinNativeLink_Decorated",          # Native -> framework/kexe
    "KotlinJsIrLink_Decorated",            # JS / Wasm klibs -> module
)
JVM_TASK_CLASSES = (
    "KotlinCompile_Decorated",             # JVM single-stage
)


def classify(op):
    cls = op.get("classFqName", "")
    if any(c in cls for c in STAGE2_TASK_CLASSES):
        return "STAGE 2 (klibs -> binary)"
    if any(c in cls for c in STAGE1_TASK_CLASSES):
        return "STAGE 1 (klib / code gen)"
    if any(c in cls for c in JVM_TASK_CLASSES):
        return "JVM-SINGLE (frontend + bytecode in one task)"
    return None  # not a Kotlin compile task


# Metrics we always want to surface in the breakdown, in display order.
PIPELINE_METRICS = [
    "GRADLE_TASK",
    "GRADLE_TASK_ACTION",
    "RUN_COMPILATION_IN_WORKER",
    "RUN_COMPILATION",
    "INCREMENTAL_COMPILATION_DAEMON",
    "NON_INCREMENTAL_COMPILATION_DAEMON",
    "NATIVE_IN_PROCESS",
    "RUN_ENTRY_POINT",
    "COMPILATION_ROUND",
    "COMPILER_PERFORMANCE",
    "COMPILER_INITIALIZATION",
    "CODE_ANALYSIS",
    "TRANSLATION_TO_IR",
    "IR_PRE_LOWERING",
    "IR_SERIALIZATION",
    "KLIB_WRITING",
    "IR_LINKING",
    "CODE_GENERATION",
    "IR_LOWERING",
    "BACKEND",
]


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def collect_per_task(op):
    """Walk buildTimesNs and aggregate by name.

    Returns:
        raw       : name -> ns reported directly under that name
        children  : parent_name -> {child_name: ns}  (only direct children)
    """
    bt = op.get("buildMetrics", {}).get("buildTimes", {}).get("buildTimesNs", [])
    raw = defaultdict(int)
    children = defaultdict(lambda: defaultdict(int))
    for md, value in bt:
        raw[md["name"]] += value
        parent = md.get("parent")
        if parent is not None:
            children[parent["name"]][md["name"]] += value
    return raw, children


def fmt_ns(ns):
    if ns is None:
        return "—"
    if ns == 0:
        return "0"
    if ns >= 1_000_000_000:
        return f"{ns/1e9:>7.2f} s"
    return f"{ns/1e6:>7.1f} ms"


def percent(part, whole):
    if not whole:
        return "      "
    return f"{100*part/whole:5.1f}%"


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def report_task(op, indent=""):
    stage = classify(op)
    if stage is None:
        return
    print(f"\n{indent}┌─ TASK  {op['path']}")
    print(f"{indent}│  stage: {stage}")
    print(f"{indent}│  class: {op['classFqName']}")
    print(f"{indent}│  wall:  {op['totalTimeMs']} ms")

    raw, children = collect_per_task(op)

    # Effective value for a metric = raw if present, else sum of *its subtree*.
    # For BACKEND the children-sum double-counts (LLVM dotted pass tree), so we
    # prefer raw whenever raw > 0.
    cp_direct_kids = children.get("COMPILER_PERFORMANCE", {})
    cg_direct_kids = children.get("CODE_GENERATION", {})

    # CODE_GENERATION effective value
    if raw.get("CODE_GENERATION"):
        derived_cg = raw["CODE_GENERATION"]
    else:
        # Children of CG are IR_LOWERING + BACKEND. Use their raw values when present.
        derived_cg = 0
        for child_name in cg_direct_kids:
            derived_cg += raw.get(child_name) or cg_direct_kids[child_name]

    # COMPILER_PERFORMANCE effective value
    if raw.get("COMPILER_PERFORMANCE"):
        derived_cp = raw["COMPILER_PERFORMANCE"]
    else:
        derived_cp = 0
        # add direct leaf children of CP (CODE_ANALYSIS, TRANSLATION_TO_IR, ...)
        for child_name, v in cp_direct_kids.items():
            if child_name == "CODE_GENERATION":
                continue  # accounted for below via derived_cg
            derived_cp += raw.get(child_name) or v
        # CODE_GENERATION is conceptually a child of CP even when not emitted as
        # a leaf under CP — add the derived value
        derived_cp += derived_cg

    # Table: raw vs children-sum for every key metric reported
    print(f"{indent}│")
    print(f"{indent}│  {'metric':<36}{'raw':>13}{'children_sum':>16}{'% of CP':>10}")
    for name in PIPELINE_METRICS:
        r = raw.get(name, 0)
        cs = sum(children.get(name, {}).values())
        if r == 0 and cs == 0:
            continue
        # % of COMPILER_PERFORMANCE for descendants only
        pct = ""
        if name in {
            "COMPILER_INITIALIZATION", "CODE_ANALYSIS", "TRANSLATION_TO_IR",
            "IR_PRE_LOWERING", "IR_SERIALIZATION", "KLIB_WRITING",
            "IR_LINKING", "CODE_GENERATION", "IR_LOWERING", "BACKEND",
        } and derived_cp:
            if name == "CODE_GENERATION":
                v = derived_cg
            elif name == "BACKEND":
                v = r  # raw is authoritative (LLVM children double-count)
            else:
                v = r if r else cs
            pct = percent(v, derived_cp)
        raw_str = fmt_ns(r) if r else "      —"
        cs_str = fmt_ns(cs) if cs else "      —"
        print(f"{indent}│    {name:<34}{raw_str:>13}{cs_str:>16}{pct:>10}")

    # Derived top-level
    print(f"{indent}│")
    if derived_cp:
        print(f"{indent}│  derived COMPILER_PERFORMANCE  = {fmt_ns(derived_cp)}")
    if derived_cg:
        print(f"{indent}│  derived CODE_GENERATION       = {fmt_ns(derived_cg)}")

    # IR_LINKING callout
    irl = raw.get("IR_LINKING", 0)
    if irl:
        print(f"{indent}│  IR_LINKING                    = {fmt_ns(irl)}  "
              f"({percent(irl, derived_cp)} of CP)  reported")
    else:
        print(f"{indent}│  IR_LINKING                    = (not reported for this task)")

    # If stage 2 but no pipeline metrics — flag explicitly
    if "STAGE 2" in stage and derived_cp == 0:
        print(f"{indent}│  ⚠ stage-2 task emits NO compiler-pipeline metrics — only wall-clock under "
              f"NON_INCREMENTAL_COMPILATION_DAEMON ({fmt_ns(raw.get('NON_INCREMENTAL_COMPILATION_DAEMON',0))})")

    # IR_PRE_LOWERING phases (top 5)
    ipl = children.get("IR_PRE_LOWERING")
    if ipl:
        top = sorted(ipl.items(), key=lambda kv: -kv[1])[:5]
        print(f"{indent}│  IR_PRE_LOWERING top phases (of {len(ipl)}):")
        for n, v in top:
            print(f"{indent}│    - {n:<54} {fmt_ns(v)}")

    # CODE_GENERATION children
    cg = children.get("CODE_GENERATION")
    if cg:
        print(f"{indent}│  CODE_GENERATION children:")
        for n, v in sorted(cg.items(), key=lambda kv: -kv[1]):
            print(f"{indent}│    - {n:<54} {fmt_ns(v)}")

    # BACKEND top children (raw BACKEND only — children sum is misleading for Native)
    be = children.get("BACKEND")
    if be:
        be_raw = raw.get("BACKEND", 0)
        be_sum = sum(be.values())
        print(f"{indent}│  BACKEND (raw={fmt_ns(be_raw)}, children_sum={fmt_ns(be_sum)}, "
              f"#children={len(be)} — use raw)")
        for n, v in sorted(be.items(), key=lambda kv: -kv[1])[:8]:
            # Truncate giant LLVM pass-manager names for readability
            short = n if len(n) <= 70 else n[:67] + "..."
            print(f"{indent}│    - {short:<70} {fmt_ns(v)}")

    print(f"{indent}└──────────────────────────────────────────────────────────────")


def process_file(path):
    with open(path) as f:
        d = json.load(f)
    print(f"\n========== {path} ==========")
    any_task = False
    for op in d.get("buildOperationRecord", []):
        if op.get("didWork") and classify(op):
            report_task(op)
            any_task = True
    if not any_task:
        print("(no Kotlin compile tasks with work in this report)")


def expand_args(args):
    files = []
    for a in args:
        if os.path.isfile(a) and a.endswith(".json"):
            files.append(a)
        elif os.path.isdir(a):
            found = sorted(glob.glob(os.path.join(a, "**", "*.json"), recursive=True))
            files.extend(found)
        else:
            print(f"warning: ignoring {a} (not a json file or directory)", file=sys.stderr)
    return files


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(1)
    files = expand_args(sys.argv[1:])
    if not files:
        print("no JSON reports found", file=sys.stderr)
        sys.exit(2)
    for f in files:
        process_file(f)


if __name__ == "__main__":
    main()
