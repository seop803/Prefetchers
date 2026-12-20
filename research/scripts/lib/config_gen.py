"""Generate per-prefetcher ChampSim configs from a single base template.

The only field that may differ between generated configs is ``L2C.prefetcher``.
Everything else (cores, cache geometry, memory timing, ...) is copied verbatim
from the template so that every baseline runs under identical conditions.
"""
import copy
import json
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
DEFAULT_TEMPLATE = os.path.join(REPO_ROOT, 'champsim_config.json')
PREFETCHER_DIR = os.path.join(REPO_ROOT, 'prefetcher')


class ConfigGenError(ValueError):
    pass


def discover_l2_prefetchers(prefetcher_dir=PREFETCHER_DIR):
    """The set of valid L2C.prefetcher values: one per prefetcher/<name>/ directory.

    ChampSim's config/modules.py resolves a module by directory name under the
    search path, so the directory name *is* the module name. Historical result
    directory names (e.g. ``spp_basic``, ``ampm_basic``) are NOT module names
    and must never be used as a substitute for this discovery.
    """
    if not os.path.isdir(prefetcher_dir):
        raise ConfigGenError(f'prefetcher directory not found: {prefetcher_dir}')
    names = set()
    for entry in os.scandir(prefetcher_dir):
        if entry.is_dir():
            names.add(entry.name)
    return names


def load_template(template_path=DEFAULT_TEMPLATE):
    with open(template_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def generate(prefetcher, template_path=DEFAULT_TEMPLATE, prefetcher_dir=PREFETCHER_DIR,
             valid_prefetchers=None):
    """Return (config_dict, template_dict) with L2C.prefetcher set to `prefetcher`.

    Raises ConfigGenError if `prefetcher` is not a real module directory, or if
    the template is missing an L2C section.
    """
    if valid_prefetchers is None:
        valid_prefetchers = discover_l2_prefetchers(prefetcher_dir)
    if prefetcher not in valid_prefetchers:
        raise ConfigGenError(
            f'unknown L2 prefetcher {prefetcher!r}; valid names (from {prefetcher_dir}): '
            f'{sorted(valid_prefetchers)}'
        )
    template = load_template(template_path)
    if 'L2C' not in template:
        raise ConfigGenError(f'template {template_path} has no L2C section')

    config = copy.deepcopy(template)
    config['L2C']['prefetcher'] = prefetcher
    return config, template


def diff_outside_l2_prefetcher(a, b):
    """Return a list of (path, a_value, b_value) for every field that differs
    between two config dicts, other than L2C.prefetcher itself.

    Used both by the config-generation test and by the runner's own
    self-check, to guarantee that swapping prefetchers never silently changes
    anything else (cache geometry, core count, memory timing, ...).
    """
    diffs = []

    def walk(pa, pb, path):
        if isinstance(pa, dict) and isinstance(pb, dict):
            keys = set(pa) | set(pb)
            for k in sorted(keys):
                walk(pa.get(k, '<missing>'), pb.get(k, '<missing>'), path + [k])
        elif isinstance(pa, list) and isinstance(pb, list):
            if len(pa) != len(pb):
                diffs.append(('.'.join(path), pa, pb))
                return
            for i, (ea, eb) in enumerate(zip(pa, pb)):
                walk(ea, eb, path + [str(i)])
        else:
            if pa != pb:
                diffs.append(('.'.join(path), pa, pb))

    walk(a, b, [])
    return [d for d in diffs if d[0] != 'L2C.prefetcher']


def common_config_sha256(config):
    """SHA-256 of a config with L2C.prefetcher normalized out, so two configs
    that differ only in which L2 prefetcher module is selected hash equal.
    Used to gate coverage computation: coverage is only valid between runs
    that share everything except the L2 prefetcher under test.
    """
    import copy as _copy
    import hashlib
    import json as _json
    normalized = _copy.deepcopy(config)
    if 'L2C' in normalized:
        normalized['L2C']['prefetcher'] = '<normalized>'
    return hashlib.sha256(_json.dumps(normalized, sort_keys=True).encode('utf-8')).hexdigest()


def write_config(config, output_path):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2, sort_keys=True)
        f.write('\n')
