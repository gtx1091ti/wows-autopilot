"""Compare saved SessionTopology + display-id diagnostics. No Windows or launch calls.

This checks for a repeat of an observed display configuration, not whether any
particular game will run. Only handles a single active output. Supply both files
from the same machine and capture. A changed result always needs review.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re


def unique(pattern, text):
    hits = re.findall(pattern, text, re.MULTILINE)
    if len(hits) != 1:
        raise ValueError(f"expected one record for {pattern}, got {len(hits)}")
    return hits[0]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(topology, identity):
    header = r"^session=(\d+) remote=(True|False) (?:timestamp|utc)=(\S+Z)$"
    session, remote, t = unique(header, topology)
    session2, remote2, u = unique(header, identity)
    check((session, remote) == (session2, remote2), "session mismatch")
    gap = abs((datetime.fromisoformat(t[:-1])-datetime.fromisoformat(u[:-1])).total_seconds())
    device_count, attached = unique(r"^devices=(\d+) attached=(\d+)$", topology)
    check(attached == '1', "need a single attached GDI display")
    source, driver, flags = unique(r"^([^\n:]*DISPLAY\d+): (.+) flags=0x([0-9A-Fa-f]+)$", topology)
    output, on, monitor = unique(r"^output=(\S+) attached=(\d+) monitor=(\w+)$", topology)
    check(on == '1' and monitor == 'True' and output == source, "DXGI output mismatch")
    check(int(flags, 16) & 1, "GDI display not attached")
    parts = re.split(r"^QDC flags=", identity, flags=re.MULTILINE)
    blocks = [p for p in parts[1:] if p.startswith("2 ")]
    check(len(blocks) == 1 and blocks[0].startswith("2 status=0 paths=1 "), "ambiguous active paths")
    active = blocks[0]
    check(unique(r"^active .*? available=(\d+) .*? flags=\w+$", active) == "1",
          "active target unavailable")
    check(unique(r"^source status=0 GDI=(\S+)$", active) == source, "active source mismatch")
    target, edid, friendly = unique(
        r"^target status=0 flags=([A-Fa-f0-9]+) edidPresent=(True|False) "
        r"friendlyNamePresent=(True|False) pathPresent=True$", active)
    target = int(target, 16)
    check(bool(target & 4) == (edid == "True"), "EDID identifier flag mismatch")
    check(not (target & 2 and friendly == "True"), "forced target with nonempty name")
    current = r" mode=-1 ok=True .*?pixels=(\d+)x(\d+) bpp=32 rate=(\d+) "
    mode = unique(r"^Enum name=" + re.escape(source) + current, parts[0])
    check(mode == unique(r"^Enum name=default" + current, parts[0]), "primary mode mismatch")
    check(min(map(int, mode[:2])) > 0, "empty primary mode")
    counts = {}
    for fmt in (28, 87, 24, 88):
        result, count = unique(rf"^DXGI1\.2 fmt={fmt} hr=(\w+) count=(\d+)$", topology)
        check(result == "00000000", f"mode query {fmt} failed")
        counts[fmt] = int(count)
    if counts[28] == 1:
        w, h, num, den = unique(
            r"^DXGI1\.2 fmt=28 hr=00000000 count=1\nfirst=(\d+)x(\d+) (\d+)/(\d+) ", topology)
        check((w, h) == mode[:2], "only DXGI mode differs from current resolution")
        check(int(den) > 0 and abs(int(num) / int(den) - int(mode[2])) < 1,
              "inconsistent refresh rate")
    # Names are observations, not proof of the installed or bound driver.
    # Do not infer compatibility from EDID, an adapter name or a changed mode.
    baseline = (int(flags, 16) == 0x04000005 and target == 2
                and counts == {28: 1, 87: 1, 24: 1, 88: 0})
    if not counts[28] and not counts[87] and not counts[88]:
        status = "no_observed_8bit_modes"
    elif remote == "False":
        status = "local_reference_only"
    elif baseline:
        status = ("repeat_remote_profile" if driver.casefold() == "microsoft remote display adapter"
                  else "similar_remote_profile_check_binding")
    else:
        status = "different_requires_review"
    return dict(status=status, remote=remote == "True", session=int(session), source=source,
                device_name=driver, device_flags=flags, gdi_devices=int(device_count),
                target_flags=target, forced_no_monitor=bool(target & 2),
                valid_edid_ids=bool(target & 4), friendly_name=(friendly == "True"),
                mode=list(map(int, mode)), mode_counts=counts,
                capture_gap_seconds=round(gap, 3))


def correlate(profile, before, after):
    """Classify a diagnostic pair bracketed by two active binding observations.

    This never returns an automatic launch decision. The archived unbracketed
    pairs remain suitable for comparisons only.
    """
    if before != after or not before.get("stable") or not before.get("monitor_parent_matches_adapter"):
        return "unstable_or_unverified_binding"
    if profile.get("status") == "insufficient_data" or not all(
        k in before and k in profile and before[k] == profile[k]
        for k in ("source", "session", "remote", "target_flags", "friendly_name")
    ):
        return "inconsistent_capture"
    if before.get("native_rdp") or before.get("inf", "").casefold() == "rdpidd.inf":
        return "native_rdp_do_not_repeat"
    if not before.get("inf") or "console" not in before:
        return "unstable_or_unverified_binding"
    if not before["remote"] or before["console"]:
        return "local_reference_only"
    if profile["status"] != "different_requires_review":
        return profile["status"]
    if profile["target_flags"] & 2 or not (profile["target_flags"] & 4):
        return "remote_no_valid_display_ids"
    return "remote_changed_review_required"


def evaluate(topology, identity):
    try:
        return inspect(topology.read_text(encoding="utf-8-sig"),
                       identity.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        return {"status": "insufficient_data", "detail": str(error)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topology", type=Path)
    parser.add_argument("identity", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.topology, args.identity), ensure_ascii=False, indent=2))
