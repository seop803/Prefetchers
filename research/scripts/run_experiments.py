#!/usr/bin/env python3
"""Reproducible ChampSim baseline experiment runner.

See research/methodology.md ("Automation") for the full walkthrough. Quick
reference:

  # sanity-check the automation itself (no build, no traces required)
  python3 research/scripts/run_experiments.py --check

  # see the exact plan without running anything
  python3 research/scripts/run_experiments.py --trace-root /path/to/traces --dry-run

  # tiny, fast sanity run (separate manifest/output tree from final results)
  python3 research/scripts/run_experiments.py --trace-root /path/to/traces --smoke

  # full baseline matrix
  python3 research/scripts/run_experiments.py --trace-root /path/to/traces \\
      --output-root research/results/reproduced \\
      --warmup-instructions 50000000 --simulation-instructions 200000000
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import build as buildlib
from lib import config_gen
from lib import filelock
from lib import hashutil
from lib import manifest as manifestlib
from lib import provenance
from lib import trace_discovery

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_PREFETCHERS = ['no', 'next_line', 'ip_stride', 'va_ampm_lite', 'spp_dev', 'bop']
DEFAULT_WORKLOADS = [
    '410.bwaves-945B',
    '429.mcf-217B',
    '433.milc-127B',
    '462.libquantum-1343B',
    '470.lbm-1274B',
    '471.omnetpp-188B',
]
SMOKE_WARMUP_INSTRUCTIONS = 0
SMOKE_SIMULATION_INSTRUCTIONS = 1_000_000

# Populated by main() so the SIGINT handler can finalize whatever run is
# currently in flight instead of leaving its manifest entry as 'running'.
_CURRENT = {'index': None, 'prefetcher': None, 'workload': None, 'entry': None, 'proc': None}
_INTERRUPTED = False


def _sigint_handler(signum, frame):
    global _INTERRUPTED
    _INTERRUPTED = True
    proc = _CURRENT['proc']
    if proc is not None and proc.poll() is None:
        proc.terminate()
    index, pf, wl, entry = (_CURRENT['index'], _CURRENT['prefetcher'],
                             _CURRENT['workload'], _CURRENT['entry'])
    if index is not None and entry is not None:
        index.mark_done(pf, wl, entry, 'interrupted', exit_code=None, elapsed_seconds=None)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--trace-root', default=None,
                    help='Directory containing *.champsimtrace.xz trace files. '
                         'Falls back to CHAMPSIM_TRACE_ROOT, a path recovered from '
                         'historical raw logs, then a project-local traces/ directory.')
    p.add_argument('--output-root', default=os.path.join('research', 'results', 'reproduced'),
                    help='Where to write configs, builds, logs, and the manifest.')
    p.add_argument('--warmup-instructions', type=int, default=50_000_000)
    p.add_argument('--simulation-instructions', type=int, default=200_000_000)
    p.add_argument('--jobs', type=int, default=1,
                    help='Parallelism for `make -j` during build, and for the number of '
                         'workload runs executed concurrently once a prefetcher is built.')
    p.add_argument('--workload', action='append', dest='workloads', default=None,
                    choices=DEFAULT_WORKLOADS,
                    help='Restrict to one workload; repeatable. Default: all.')
    p.add_argument('--prefetcher', action='append', dest='prefetchers', default=None,
                    help='Restrict to one L2 prefetcher module name; repeatable. Default: all.')
    p.add_argument('--dry-run', action='store_true', help='Print the plan; touch nothing.')
    p.add_argument('--smoke', action='store_true',
                    help='Small, fast sanity run. Uses its own output subtree and manifest '
                         '(never mixed into the final baseline results).')
    p.add_argument('--resume', action='store_true',
                    help='Also rerun entries left failed/interrupted by a previous invocation.')
    p.add_argument('--force', action='store_true',
                    help='Rerun everything, including entries already marked success.')
    p.add_argument('--build-only', action='store_true', help='Build binaries; run nothing.')
    p.add_argument('--parse-only', action='store_true',
                    help='Skip build+run; only (re)parse existing logs under --output-root.')
    p.add_argument('--allow-dirty', action='store_true',
                    help='Permit a final (non-smoke) run with a dirty working tree.')
    p.add_argument('--check', action='store_true',
                    help='Validate the automation itself (config generation, module discovery, '
                         'git state) and exit; does not require traces or a build.')
    return p.parse_args(argv)


def should_run(existing_entry, force, resume):
    """Decide whether a (prefetcher, workload) run should execute, given its
    prior manifest entry (or None if never attempted).

    - success: skip, unless --force.
    - failed / interrupted: skip unless --resume or --force.
    - pending / running (a stale 'running' left by a killed process, which
      sweep_stale_running() has already downgraded to 'interrupted') / never
      attempted: run.
    """
    if existing_entry is None:
        return True
    if force:
        return True
    status = existing_entry['status']
    if status == 'success':
        return False
    if status in ('failed', 'interrupted'):
        return resume
    return True


def run_type_of(args):
    return 'smoke' if args.smoke else 'final'


def resolve_prefetchers(explicit):
    discovered = config_gen.discover_l2_prefetchers()
    if explicit:
        unknown = [p for p in explicit if p not in discovered]
        if unknown:
            raise SystemExit(
                f'error: unknown L2 prefetcher(s) {unknown}; valid modules under '
                f'prefetcher/: {sorted(discovered)}'
            )
        return explicit
    missing = [p for p in DEFAULT_PREFETCHERS if p not in discovered]
    if missing:
        print(f'warning: default prefetcher list expects {missing} but no such '
              f'module directory exists under prefetcher/ -- skipping them', file=sys.stderr)
    return [p for p in DEFAULT_PREFETCHERS if p in discovered]


def do_check(args):
    ok = True
    print('== config generation ==')
    try:
        discovered = config_gen.discover_l2_prefetchers()
        print(f'  discovered L2 prefetcher modules: {sorted(discovered)}')
        configs = {}
        for name in sorted(discovered):
            cfg, template = config_gen.generate(name, valid_prefetchers=discovered)
            configs[name] = cfg
            if cfg['L2C']['prefetcher'] != name:
                print(f'  FAIL: generated config for {name} did not set L2C.prefetcher')
                ok = False
        names = sorted(configs)
        for a, b in zip(names, names[1:]):
            diffs = config_gen.diff_outside_l2_prefetcher(configs[a], configs[b])
            if diffs:
                print(f'  FAIL: {a} vs {b} differ outside L2C.prefetcher: {diffs}')
                ok = False
        print('  OK: every generated config is identical outside L2C.prefetcher')
    except config_gen.ConfigGenError as e:
        print(f'  FAIL: {e}')
        ok = False

    print('== L2 prefetch_activate policy (recorded, not changed) ==')
    template = config_gen.load_template()
    print(f'  L2C.prefetch_activate = {template["L2C"].get("prefetch_activate")!r}')

    print('== git state ==')
    info = provenance.git_info(REPO_ROOT)
    print(f'  commit={info["commit"]} dirty={info["dirty"]} '
          f'upstream_champsim_commit={info["upstream_champsim_commit"]}')

    print('== trace root ==')
    try:
        root, source = trace_discovery.resolve_trace_root(args.trace_root)
        print(f'  resolved: {root} (via {source})')
        for wl in DEFAULT_WORKLOADS:
            path = trace_discovery.find_trace(root, wl)
            print(f'  {wl}: {"found -> " + path if path else "NOT FOUND"}')
    except trace_discovery.TraceDiscoveryError as e:
        print(f'  (not resolvable, non-fatal for --check): {e}')

    print('OK' if ok else 'FAILED')
    return 0 if ok else 1


def check_dirty_gate(args, run_type):
    if run_type != 'final' or args.build_only or args.parse_only or args.dry_run:
        return
    info = provenance.git_info(REPO_ROOT)
    if info['dirty'] and not args.allow_dirty:
        raise SystemExit(
            'refusing to run the final baseline matrix with a dirty working tree '
            '(uncommitted changes could silently change what is being measured).\n'
            'Commit/stash your changes, or pass --allow-dirty to override.'
        )


def output_looks_complete(stdout_text):
    """Cheap completeness check the runner itself can do; the parser does the
    authoritative version. Rejects empty/truncated output and duplicate ROI
    sections so a crashed run never gets marked 'success'."""
    roi_count = stdout_text.count('Region of Interest Statistics')
    if roi_count != 1:
        return False, f'expected exactly one ROI section, found {roi_count}'
    if 'cumulative IPC' not in stdout_text:
        return False, 'no cumulative IPC line found'
    if 'DEMAND MISS (LOAD+RFO)' not in stdout_text:
        return False, 'no per-cache DEMAND MISS line found'
    return True, None


def plan(args):
    run_type = run_type_of(args)
    prefetchers = resolve_prefetchers(args.prefetchers)
    workloads = args.workloads or DEFAULT_WORKLOADS
    warmup = args.warmup_instructions
    sim = args.simulation_instructions
    if args.smoke and args.warmup_instructions == 50_000_000 and args.simulation_instructions == 200_000_000:
        warmup, sim = SMOKE_WARMUP_INSTRUCTIONS, SMOKE_SIMULATION_INSTRUCTIONS
    return run_type, prefetchers, workloads, warmup, sim


def main(argv=None):
    args = parse_args(argv)

    if args.check:
        return do_check(args)

    run_type, prefetchers, workloads, warmup, sim = plan(args)
    check_dirty_gate(args, run_type)

    output_root = os.path.abspath(os.path.join(args.output_root, run_type))
    configs_dir = os.path.join(output_root, 'configs')
    build_root = os.path.join(output_root, 'build')
    runs_root = os.path.join(output_root, 'runs')
    manifest_path = os.path.join(output_root, 'manifest.json')

    trace_root = None
    trace_source = None
    if not args.build_only:
        try:
            trace_root, trace_source = trace_discovery.resolve_trace_root(args.trace_root)
        except trace_discovery.TraceDiscoveryError as e:
            if args.dry_run or args.parse_only:
                print(f'(no trace root resolved: {e})')
            else:
                raise SystemExit(f'error: {e}')

    discovered = config_gen.discover_l2_prefetchers()
    git = provenance.git_info(REPO_ROOT)
    compiler = provenance.compiler_info()
    host = provenance.host_info()

    print(f'run_type={run_type} prefetchers={prefetchers} workloads={workloads} '
          f'warmup={warmup} sim={sim} jobs={args.jobs}')
    if trace_root:
        print(f'trace_root={trace_root} (via {trace_source})')

    if args.parse_only:
        print('--parse-only: nothing to build or run here; use parse_results.py to '
              f'parse logs under {runs_root}')
        return 0

    index = manifestlib.RunIndex(manifest_path, run_type)
    index.sweep_stale_running()

    if not args.dry_run:
        signal.signal(signal.SIGINT, _sigint_handler)
        signal.signal(signal.SIGTERM, _sigint_handler)
    _CURRENT['index'] = index

    if not args.dry_run:
        os.makedirs(configs_dir, exist_ok=True)

    for prefetcher in prefetchers:
        if _INTERRUPTED:
            break
        config_path = os.path.join(configs_dir, f'{prefetcher}.json')
        cfg, template = config_gen.generate(prefetcher, valid_prefetchers=discovered)
        if args.dry_run:
            print(f'[dry-run] would write config {config_path} (L2C.prefetcher={prefetcher})')
        else:
            config_gen.write_config(cfg, config_path)
        config_sha256 = hashutil.sha256_bytes(json.dumps(cfg, sort_keys=True).encode('utf-8'))
        config_sha256_common = config_gen.common_config_sha256(cfg)

        build_dir = os.path.join(build_root, prefetcher)
        binary_path = buildlib.binary_path(build_dir, cfg.get('executable_name', 'champsim'))
        build_cmd_record = None

        if not args.dry_run:
            with filelock.locked(os.path.join(build_dir, '.build.lock')):
                up_to_date = buildlib.is_up_to_date(build_dir, config_sha256,
                                                     cfg.get('executable_name', 'champsim'))
                if up_to_date and not args.force:
                    print(f'[{prefetcher}] build up to date, skipping ({binary_path})')
                else:
                    print(f'[{prefetcher}] building into {build_dir} ...')
                    ok, rc, cmds = buildlib.build(config_path, config_sha256, build_dir,
                                                   jobs=args.jobs,
                                                   executable_name=cfg.get('executable_name', 'champsim'))
                    build_cmd_record = cmds
                    if not ok:
                        print(f'[{prefetcher}] BUILD FAILED (exit {rc}); see '
                              f'{build_dir}/*.stderr.log. Command: {cmds}', file=sys.stderr)
                        continue
        else:
            print(f'[dry-run] would build {prefetcher} into {build_dir}')

        if args.build_only:
            continue

        for workload in workloads:
            if _INTERRUPTED:
                break
            existing = index.get(prefetcher, workload)
            if not should_run(existing, args.force, args.resume):
                reason = 'already succeeded (use --force to rerun)' if existing['status'] == 'success' \
                    else f'previously {existing["status"]} (pass --resume or --force to rerun)'
                print(f'[{prefetcher}/{workload}] skipping: {reason}')
                continue

            run_dir = os.path.join(runs_root, prefetcher, workload)
            stdout_path = os.path.join(run_dir, 'stdout.log')
            stderr_path = os.path.join(run_dir, 'stderr.log')

            trace_prov = None
            if trace_root:
                trace_path = trace_discovery.find_trace(trace_root, workload)
                if trace_path:
                    trace_prov = trace_discovery.trace_provenance(trace_path, workload)

            if args.dry_run:
                print(f'[dry-run] would run {prefetcher}/{workload}: '
                      f'{binary_path} --warmup-instructions {warmup} '
                      f'--simulation-instructions {sim} '
                      f'{trace_prov["trace_path"] if trace_prov else "<trace not found>"}')
                continue

            if not trace_prov:
                print(f'[{prefetcher}/{workload}] SKIPPED: trace not found under {trace_root}',
                      file=sys.stderr)
                continue

            os.makedirs(run_dir, exist_ok=True)
            sim_command = [binary_path, '--warmup-instructions', str(warmup),
                            '--simulation-instructions', str(sim), trace_prov['trace_path']]

            entry = manifestlib.new_entry(
                schema_version=manifestlib.SCHEMA_VERSION,
                run_type=run_type,
                prefetcher=prefetcher,
                workload=workload,
                repo_commit=git['commit'],
                repo_dirty=git['dirty'],
                upstream_champsim_commit=git['upstream_champsim_commit'],
                trace=trace_prov,
                config_path=os.path.relpath(config_path, REPO_ROOT),
                config_sha256=config_sha256,
                config_sha256_common=config_sha256_common,
                build_command=build_cmd_record,
                simulation_command=sim_command,
                warmup_instructions=warmup,
                simulation_instructions=sim,
                num_cores=cfg.get('num_cores'),
                l2_prefetch_activate=cfg['L2C'].get('prefetch_activate'),
                compiler=compiler,
                host=host,
                stdout_path=os.path.relpath(stdout_path, REPO_ROOT),
                stderr_path=os.path.relpath(stderr_path, REPO_ROOT),
            )
            index.mark_running(prefetcher, workload, entry)
            _CURRENT.update(prefetcher=prefetcher, workload=workload, entry=entry)

            print(f'[{prefetcher}/{workload}] running ...')
            start = time.time()
            with open(stdout_path, 'w', encoding='utf-8') as out, \
                 open(stderr_path, 'w', encoding='utf-8') as err:
                proc = subprocess.Popen(sim_command, stdout=out, stderr=err)
                _CURRENT['proc'] = proc
                exit_code = proc.wait()
            elapsed = time.time() - start
            _CURRENT['proc'] = None

            if _INTERRUPTED:
                break

            with open(stdout_path, 'r', encoding='utf-8', errors='ignore') as f:
                stdout_text = f.read()
            complete, reason = output_looks_complete(stdout_text)
            status = 'success' if (exit_code == 0 and complete) else 'failed'
            entry['output_valid'] = complete
            entry['output_issue'] = reason
            index.mark_done(prefetcher, workload, entry, status, exit_code, elapsed)
            print(f'[{prefetcher}/{workload}] {status} (exit={exit_code}, {elapsed:.1f}s)'
                  + (f' -- {reason}' if reason else ''))

    _CURRENT['index'] = None
    return 1 if _INTERRUPTED else 0


if __name__ == '__main__':
    sys.exit(main())
