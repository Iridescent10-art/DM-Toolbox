"""Compare two recorded runs: device VRAM, how long it stayed high, and which process groups moved.

Like `summary` and `diff`, this only reads saved files and collects nothing. Device VRAM is the recorded
`vram_used`. Process peaks use measured `vram_bytes` only, grouped the way `summary` groups them.
A `null` stays unknown and a measured 0 stays 0. Inferred memory and compressed graphics are not added in.
"""

from __future__ import annotations

import math

from .diff import adapter_identity, compare_adapter_identities
from .llm import gb
from .summary import _VRAM_USED, _number, _processes, _span, _when, load, split_runs

GiB = 1 << 30


def compare_paths(baseline_path: str, candidate_path: str, *, baseline_run: int | None = None,
                  candidate_run: int | None = None, threshold_gib: float | None = None) -> dict:
    """Compare one run from each record file. Run numbers are 1-based. A file with one run is selected itself."""
    errors = []
    chosen = []
    for path, number, flag, role in ((baseline_path, baseline_run, "--baseline-run", "baseline"),
                                     (candidate_path, candidate_run, "--candidate-run", "candidate")):
        try:
            chosen.append(_choose(path, number, flag, role))
        except ValueError as error:
            errors.append(str(error))
    if errors:
        raise ValueError("\n".join(errors))
    (baseline, b_warn, b_index, b_count, b_skipped), (candidate, c_warn, c_index, c_count, c_skipped) = chosen
    b0, c0 = baseline[0], candidate[0]
    if b0.get("gpu") != c0.get("gpu") or b0.get("backend") != c0.get("backend"):
        raise ValueError(f"runs are from different GPUs or backends: "
                         f"{b0.get('gpu')} ({b0.get('backend')}) vs {c0.get('gpu')} ({c0.get('backend')})")
    check, note = _adapter_check(baseline, candidate)
    threshold = _threshold_bytes(threshold_gib)
    warnings = [w for w in (note, b_warn, c_warn) if w]
    b_peak, b_avg = _vram_stats(baseline)
    c_peak, c_avg = _vram_stats(candidate)
    metrics = [
        _pair("peak_device_vram_bytes", "Peak device VRAM", "bytes", b_peak, c_peak),
        _pair("average_device_vram_bytes", "Average device VRAM", "bytes", b_avg, c_avg),
    ]
    if threshold is not None:
        b_above, b_cover = _threshold_time(baseline, threshold)
        c_above, c_cover = _threshold_time(candidate, threshold)
        metrics += [
            _pair("seconds_above", f"Estimated time above {threshold_gib:g} GiB", "seconds", b_above, c_above),
            _pair("coverage_seconds", "Usable VRAM coverage", "seconds", b_cover, c_cover),
        ]
    return {
        "baseline": _run_info(baseline_path, baseline, b_index, b_count, b_skipped),
        "candidate": _run_info(candidate_path, candidate, c_index, c_count, c_skipped),
        "adapter_check": check, "adapter_note": note, "warnings": warnings,
        **({} if threshold is None else {"threshold_bytes": threshold}),
        "metrics": metrics, "groups": _groups(baseline, candidate),
    }


def _choose(path: str, number: int | None, flag: str, role: str):
    samples, skipped = load(path)
    if not samples:
        raise ValueError(f"{path} has no gputaskman record snapshots")
    runs = split_runs(samples)
    if number is None:
        if len(runs) != 1:
            raise ValueError(_menu(path, flag, runs))
        number = 1
    elif not 1 <= number <= len(runs):
        raise ValueError(f"{flag} must be from 1 to {len(runs)} for {path}\n{_menu(path, flag, runs)}")
    warn = _skipped(role, path, skipped)
    return runs[number - 1], warn, number, len(runs), skipped


def _menu(path: str, flag: str, runs: list[list[dict]]) -> str:
    lines = [f"{path} has {len(runs)} runs; pass {flag} N"]
    for i, run in enumerate(runs, 1):
        seconds = run[-1]["taken"] - run[0]["taken"]
        lines.append(f"  {i}: {run[0].get('gpu') or 'unknown GPU'} ({run[0].get('backend')}), "
                     f"{len(run)} sample(s) over {_span(seconds)}, "
                     f"{_when(run[0]['taken'])} to {_when(run[-1]['taken'])}")
    return "\n".join(lines)


def _adapter_check(baseline: list[dict], candidate: list[dict]) -> tuple[str, str | None]:
    """The strongest adapter match between the two runs. Any conflicting pair still refuses."""
    left = _identities(baseline) or [{}]
    right = _identities(candidate) or [{}]
    best_rank = -1
    best: tuple[str, str | None] = ("name-only", None)
    for b in left:
        for c in right:
            check, note = compare_adapter_identities(b, c, candidate[0])
            rank = {"pci": 2, "key": 1, "name-only": 0}[check]
            if rank > best_rank or (rank == best_rank and note is None):
                best_rank, best = rank, (check, note)
    return best


def _identities(run: list[dict]) -> list[dict]:
    found: list[dict] = []
    for sample in run:
        identity = adapter_identity(sample)
        if identity and identity not in found:
            found.append(identity)
    return found


def _threshold_bytes(gib: float | None):
    if gib is None:
        return None
    if isinstance(gib, bool) or not isinstance(gib, (int, float)) or not math.isfinite(gib) or gib < 0:
        raise ValueError("--vram-above-gib must be a finite number zero or greater")
    raw = gib * GiB
    if not math.isfinite(raw):
        raise ValueError("--vram-above-gib must be a finite number zero or greater")
    return int(raw) if raw == int(raw) else raw


def _vram_stats(run: list[dict]) -> tuple:
    values = [v for v in (_number(_VRAM_USED(s)) for s in run) if v is not None]
    if not values:
        return None, None
    return max(values), sum(values) / len(values)


def _threshold_time(run: list[dict], threshold) -> tuple:
    """Seconds strictly above `threshold`, and seconds of usable coverage.

    An interval runs from one sample to the next in the run. It counts only when both have a finite
    `taken` and device `vram_used`, and time moves forward. The duration is charged to the earlier
    reading. A sample without a reading is a break, so the samples around it are not joined. The last
    sample adds no time. With no usable interval the above-threshold estimate is unknown and coverage is 0.
    """
    above = 0
    cover = 0
    usable = False
    for earlier, later in zip(run, run[1:]):
        start, end = _number(earlier.get("taken")), _number(later.get("taken"))
        before = _number(_VRAM_USED(earlier))
        after = _number(_VRAM_USED(later))
        if None in (start, end, before, after) or end <= start:
            continue
        duration = end - start
        usable = True
        cover += duration
        if before > threshold:
            above += duration
    return (above, cover) if usable else (None, cover)


def _groups(baseline: list[dict], candidate: list[dict]) -> list[dict]:
    before = {(p["host"], p["name"]): p["peak_vram_bytes"] for p in _processes(baseline)}
    after = {(p["host"], p["name"]): p["peak_vram_bytes"] for p in _processes(candidate)}
    rows = []
    for host, name in dict.fromkeys((*before, *after)):
        key = (host, name)
        if key in before and key in after:
            side, b_peak, c_peak = "both", before[key], after[key]
        elif key in before:
            side, b_peak, c_peak = "baseline", before[key], None
        else:
            side, b_peak, c_peak = "candidate", None, after[key]
        change = None if side != "both" or b_peak is None or c_peak is None else c_peak - b_peak
        rows.append({"name": name, "host": host, "side": side,
                     "baseline_peak_vram_bytes": b_peak, "candidate_peak_vram_bytes": c_peak,
                     "change_vram_bytes": change})
    rows.sort(key=lambda g: (g["change_vram_bytes"] is None,
                             -(abs(g["change_vram_bytes"]) if g["change_vram_bytes"] is not None else 0),
                             g["name"] or "", g["host"] or ""))
    return rows


def _pair(name: str, label: str, unit: str, baseline, candidate) -> dict:
    change = None if baseline is None or candidate is None else candidate - baseline
    return {"name": name, "label": label, "unit": unit,
            "baseline": baseline, "candidate": candidate, "change": change}


def _run_info(path: str, run: list[dict], index: int, run_count: int, skipped: int) -> dict:
    return {"path": path, "run": index, "run_count": run_count, "gpu": run[0].get("gpu"),
            "backend": run[0].get("backend"), "samples": len(run),
            "start": run[0]["taken"], "end": run[-1]["taken"],
            "seconds": run[-1]["taken"] - run[0]["taken"], "skipped_lines": skipped}


def _skipped(role: str, path: str, count: int) -> str | None:
    if not count:
        return None
    return f"{role} {path}: {count} line(s) that do not parse as a snapshot were skipped."


# ---------------------------------------------------------------- text


def _bytes(v) -> str:
    return "n/a" if v is None else gb(v)


def _signed_bytes(v) -> str:
    if v is None:
        return "n/a"
    text = gb(abs(v))
    if text == "0 MB":
        return text
    return ("+" if v > 0 else "-") + text


def _sec(v) -> str:
    return f"{float(v):.3f}".rstrip("0").rstrip(".") + " s"


def _signed_sec(v) -> str:
    if v is None:
        return "n/a"
    text = _sec(abs(v))
    if text == "0 s":
        return text
    return ("+" if v > 0 else "-") + text


def _cell(v, unit: str) -> str:
    if v is None:
        return "n/a"
    return _bytes(v) if unit == "bytes" else _sec(v)


def _signed(v, unit: str) -> str:
    return _signed_bytes(v) if unit == "bytes" else _signed_sec(v)


def _group_label(g: dict) -> str:
    host = g["host"]
    prefix = "W:" if host == "windows" else "H:" if host else ""
    return prefix + (g["name"] or "?")


def to_text(d: dict) -> str:
    out = ["gputaskman compare"]
    for warning in d["warnings"]:
        out.append("Warning: " + warning)
    for role in ("baseline", "candidate"):
        run = d[role]
        out.append(f"{role.capitalize()} run {run['run']}: {run['gpu'] or 'unknown GPU'} ({run['backend']}), "
                   f"{run['samples']} sample(s) over {_span(run['seconds'])}")
    out += ["", f"{'METRIC':<32} {'BASELINE':>12} {'CANDIDATE':>12} {'CHANGE':>12}"]
    for metric in d["metrics"]:
        unit = metric["unit"]
        out.append(f"{metric['label']:<32} {_cell(metric['baseline'], unit):>12} "
                   f"{_cell(metric['candidate'], unit):>12} {_signed(metric['change'], unit):>12}")
    groups = d["groups"]
    out.append("")
    if not groups:
        out.append("No process groups in either run.")
        return "\n".join(out)
    out.append(f"{'GROUP':<32} {'BASELINE':>12} {'CANDIDATE':>12} {'CHANGE':>12}")
    for g in groups:
        suffix = "" if g["side"] == "both" else f"  {g['side']} only"
        out.append(f"{_group_label(g)[:32]:<32} {_bytes(g['baseline_peak_vram_bytes']):>12} "
                   f"{_bytes(g['candidate_peak_vram_bytes']):>12} {_signed_bytes(g['change_vram_bytes']):>12}{suffix}")
    out.append("Group peaks count measured vram_bytes only, summed for the same group in a sample. "
               "Inferred memory and compressed graphics are not included. "
               "Peaks can fall at different samples, so these changes do not add up to the device change.")
    return "\n".join(out)
