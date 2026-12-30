"""Read-only format survey for TokenCalc. Python 3.14+, no dependencies.

Print only aggregate diagnostics. This is a feasibility probe, not a usage
ledger. It compares records within each physical file, including any replays.
"""

import argparse
import json
from collections import Counter
from compression import zstd
from pathlib import Path


def total(value):
    if isinstance(value, dict):
        n = value.get("total_tokens")
        if type(n) is int and n >= 0:
            return n
    return None


def inspect(path, responses):
    compressed = path.name.endswith(".zst")
    stats = Counter(compressed_files=int(compressed), plain_files=int(not compressed))
    owner = last_snapshot = last_thread = None
    reported = 0
    local_ids = set()
    with (zstd.open if compressed else open)(path, "rb") as stream:
        for line in stream:
            # Fast path for the observed JSONL layout. Ignore unrelated records.
            header = line[:256]
            if not (b'"token_usage_record"' in header or b'"token_count"' in header
                    or b'"session_meta"' in header):
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                stats["unreadable_candidate_lines"] += 1
                continue
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                continue
            payload = row["payload"]
            kind = row.get("type")
            if kind == "session_meta":
                if owner is not None:
                    stats["extra_metadata_rows"] += 1
                    continue
                owner = payload.get("id")
                stats["files_with_parent"] += int(bool(payload.get("parent_thread_id")))
                stats["files_with_fork_marker"] += int(bool(payload.get("forked_from_id")))
            elif kind == "token_usage_record":
                usage = payload.get("usage")
                count = total(usage)
                if count is None:
                    stats["invalid_usage"] += 1
                    continue
                stats["response_rows"] += 1
                stats["missing_model"] += int(not payload.get("model"))
                if owner and payload.get("thread_id") != owner:
                    stats["different_owner"] += 1
                rid = payload.get("response_id")
                if isinstance(rid, str) and rid:
                    if rid in local_ids or rid in responses:
                        stats["repeated_response_ids"] += 1
                    local_ids.add(rid)
                else:
                    stats["missing_response_id"] += 1
                reported += count
                last_thread = total(payload.get("thread_token_usage"))
                i, o = usage.get("input_tokens"), usage.get("output_tokens")
                if type(i) is not int or type(o) is not int or i + o != count:
                    stats["unbalanced_responses"] += 1
            elif kind == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info")
                snap = info.get("total_token_usage") if isinstance(info, dict) else None
                if total(snap) is None:
                    stats["missing_snapshot"] += 1
                    continue
                stats["snapshots"] += 1
                if snap == last_snapshot:
                    stats["repeated_snapshots"] += 1
                last_snapshot = snap
    responses.update(local_ids)
    if stats["response_rows"]:
        stats["files_with_responses"] += 1
        if last_thread is not None:
            stats["thread_match" if reported == last_thread else "thread_difference"] += 1
        if last_snapshot is not None:
            stats["snapshot_match" if reported == total(last_snapshot)
                  else "snapshot_difference"] += 1
    elif last_snapshot is not None:
        stats["files_snapshot_only"] += 1
    else:
        stats["files_no_observed_usage"] += 1
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Local Codex sessions directory")
    folder = parser.parse_args().folder
    if not folder.is_dir():
        parser.error("Choose an existing session directory")
    results, responses = Counter(), set()
    for path in folder.rglob("rollout-*.jsonl*"):
        if path.is_symlink() or not path.name.endswith((".jsonl", ".jsonl.zst")):
            continue
        try:
            results.update(inspect(path, responses))
        except (OSError, EOFError, zstd.ZstdError):
            results["unreadable_files"] += 1
    results["unique_response_ids"] = len(responses)
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
