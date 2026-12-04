"""Pre-declared gap checks for the frozen v2 validation. Descriptive only; run once, after the window closes.

Check A: is verified-result coverage even across the hours of the day?
Check B: do the rule verdicts change if coins first seen shortly after a gap are left out?

Neither check changes the pre-registered v2 verdict. The numbers below are fixed in
docs/V2_GAP_CHECKS_PREDECLARED.md and are deliberately not command-line options.

Run: python -B -m diagnostics.v2_gap_checks --snapshot-in /app/reports/<final snapshot>.json
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta

from backend.app.analysis import offline_score_experiments as v1
from backend.app.analysis import offline_score_experiments_v2 as v2
from backend.app.analysis.backtest_readiness import VERIFIED, classify_outcome
from backend.app.services.outcome_timing import utc_naive

GAP_MINUTES = 30      # a gap: this long with no recorded signal
AFTERMATH_HOURS = 2   # the aftermath: this long after the first signal following a gap
GAP = timedelta(minutes=GAP_MINUTES)
AFTERMATH = timedelta(hours=AFTERMATH_HOURS)


def find_gaps(rows, window_start, window_end):
    """Stretches with no recorded signal for at least GAP_MINUTES, as (last signal before, first signal after)."""
    times = sorted(utc_naive(r.detected_at) for r in rows if isinstance(r.detected_at, datetime))
    return [(before, after) for before, after in zip(times, times[1:])
            if after - before >= GAP and after > window_start and before < window_end]


def in_aftermath(when, gaps):
    when = utc_naive(when)
    return any(after <= when < after + AFTERMATH for _, after in gaps)


def without_aftermath(window_splits, gaps):
    """Drop whole coins (including their later returning-coin results) first seen in an aftermath."""
    dropped = {o.row.token_address for o in window_splits['DISCOVERY'] if in_aftermath(o.row.detected_at, gaps)}
    kept = {life: [o for o in window_splits[life] if o.row.token_address not in dropped] for life in v1.LIFECYCLES}
    return kept, dropped


def hourly_coverage(window_splits, now):
    """Eligible signals and verified 1h results by UTC hour of detection (both coin types together)."""
    seen, verified = defaultdict(int), defaultdict(int)
    for life in v1.LIFECYCLES:
        for o in window_splits[life]:
            hour = utc_naive(o.row.detected_at).hour
            seen[hour] += 1
            if classify_outcome(o.row, v1.HOUR, now) == VERIFIED:
                verified[hour] += 1
    return seen, verified


def screen_statuses(window_splits, now, protocol):
    """Each rule's status from the same screen as the official run, on the given eligible observations."""
    statuses = {}
    for life in v1.LIFECYCLES:
        eligible = window_splits[life]
        baseline = v1.evaluation(eligible, eligible, now, protocol)
        results, comparisons = {}, {}
        for name in v2.HYPOTHESES[life]:
            kept, missing = v2.choose(eligible, life, name)
            results[name] = v1.evaluation(kept, eligible, now, protocol)
            comparisons[name] = v2.compare(results[name], baseline, life, protocol)
            if missing:
                comparisons[name]['status'] = ('INCONCLUSIVE' if comparisons[name]['status'] != v2.INSUFFICIENT
                                               else v2.INSUFFICIENT)
        for name in v2.HYPOTHESES[life]:
            if name == 'BASELINE':
                continue
            status = comparisons[name]['status']
            if (name == 'R_CLEAN_MIDBAND' and v2.compare(results[name], results['R_CLEAN'], life, protocol)['status']
                    != 'DIRECTIONALLY_SUPPORTED'):
                status = 'INCONCLUSIVE' if status != v2.INSUFFICIENT else status
            statuses[name] = status
    return statuses


def report_text(rows, now, protocol, offset_hours=-5):
    start, end = protocol.bounds()['VALIDATION']
    splits, _ = v1.prepare(rows, now, protocol)
    window = splits['VALIDATION']
    official = v2.build_report(rows, now=now, protocol=protocol)
    lines = ['# Pre-declared gap checks for frozen validation v2', '',
             'Descriptive only. The pre-registered v2 verdict is unchanged by anything below.', '',
             f"Snapshot: {v1.utc_text(now)} | window {v1.utc_text(start)} through {v1.utc_text(end)}",
             f"Official run: freeze alerts {official['freeze_alerts']} | integrity alerts {official['integrity_alerts']}"]

    gaps = find_gaps(rows, start, end)
    total = sum((after - before).total_seconds() for before, after in gaps) / 3600
    lines += ['', f'## Gaps found ({GAP_MINUTES}+ minutes with no recorded signal): {len(gaps)}, about {total:.1f} hours in all']
    lines += [f"  {before:%m-%d %H:%M} to {after:%m-%d %H:%M} UTC  ({int((after - before).total_seconds() // 60)} minutes)"
              for before, after in gaps]

    seen, verified = hourly_coverage(window, now)
    all_signals = sum(seen.values())
    average = all_signals / 24 if all_signals else 0
    lines += ['', '## Check A: coverage by hour of the day', '',
              'UTC hour | your clock | eligible signals | verified 1h results | % verified']
    for hour in range(24):
        share = f'{100 * verified[hour] / seen[hour]:.1f}' if seen[hour] else '-'
        lines.append(f'   {hour:02d}:00 |    {(hour + offset_hours) % 24:02d}:00   | {seen[hour]:>16} | {verified[hour]:>19} | {share:>10}')
    thin = [f'{hour:02d}:00' for hour in range(24) if seen[hour] < 0.5 * average]
    shares = [verified[h] / seen[h] for h in range(24) if seen[h]]
    spread = f'{100 * min(shares):.1f}% to {100 * max(shares):.1f}%' if shares else 'n/a'
    lines += ['', f"Thin hours (fewer than half the average of {average:.0f} signals per hour): {thin or 'none'}",
              f'Verified share ranges from {spread} across the hours.',
              'Read: even means the gaps did not skew time of day. Uneven means the result mostly describes the '
              'hours the system was running, and the write-up says so.']

    kept, dropped = without_aftermath(window, gaps)
    first_time = len({o.row.token_address for o in window['DISCOVERY']})
    share_dropped = f'{100 * len(dropped) / first_time:.1f}' if first_time else '0.0'
    lines += ['', f'## Check B: leave out coins first seen in the {AFTERMATH_HOURS} hours after a gap', '',
              f'Coins dropped: {len(dropped)} of {first_time} first-time coins ({share_dropped}%), with their later results.', '']
    before_status = screen_statuses(window, now, protocol)
    after_status = screen_statuses(kept, now, protocol)
    lines.append(f"{'Rule':<18} {'Official screen':<28} {'Without aftermath':<28} Same?")
    changed = 0
    for name in before_status:
        same = before_status[name] == after_status[name]
        changed += not same
        lines.append(f'{name:<18} {before_status[name]:<28} {after_status[name]:<28} {"yes" if same else "CHANGED"}')
    lines += ['', f'{changed} of {len(before_status)} rules changed status.',
              'Read: a rule that is DIRECTIONALLY_SUPPORTED officially but not here is "supported but fragile". '
              'A rule that passes only without the aftermath is not a pass; the official verdict stands.']
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot-in', required=True, help='the final snapshot saved by the v2 run')
    parser.add_argument('--local-offset-hours', type=int, default=-5, help='your clock minus UTC (default -5)')
    args = parser.parse_args(argv)
    protocol = v2.load_protocol()
    if protocol is None:
        print('v2 is not locked, so there is nothing to check.')
        return
    snapshot = v1.read_snapshot(args.snapshot_in)
    now = v1.parse_time(snapshot['snapshot_utc'])
    state = v2.window_state(now, protocol)
    if state != 'CLOSED':
        print(f'The v2 window is {state}. These checks only run on a snapshot taken after it has closed and settled.')
        return
    print(report_text(v1.unpack_rows(snapshot['rows']), now, protocol, args.local_offset_hours))


if __name__ == '__main__':
    main()
