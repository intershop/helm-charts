#!/usr/bin/env python3
"""Migrate Intershop ICM Helm values (charts icm, icm-as, icm-web and icm-job) to newer chart versions.

The tool applies migrations to values files and Flux HelmReleases. Each chart owns its migrations in
``charts/<chart>/scripts/migrations/*.py`` (e.g. charts/icm-web/scripts/migrations/icm_web_1_3_0.py).
The tool loads them from the chart directories of this repository, so run it from a checkout or an
extracted archive of the repository. Each migration is described in the migration guide of its chart.
All migrations are idempotent, so the tool can run on values of any version: a migration that has
nothing to do changes nothing. ``--list`` shows the migrations.

The values of a chart are searched in these documents:
  * Flux ``HelmRelease`` of the chart itself (e.g. ``icm-web``): ``spec.values``
  * Flux ``HelmRelease`` of the umbrella chart ``icm``: ``spec.values.<chart>`` (e.g. ``spec.values.icm-web``),
    only for the charts the umbrella chart includes (icm-as, icm-web)
  * Flux ``HelmRelease`` without a chart name (e.g. a Kustomize patch): both locations
  * Flux ``HelmRelease`` with ``spec.chartRef`` (chart unknown): both locations, with a warning when
    values were migrated, because the referenced chart may not be an ICM chart
  * any other YAML mapping (a values file): both locations

The job server is configured in the icm-as values (``job``), so migrations of the icm-as chart cover it.
The icm-job chart (job controller, deployed separately) is not part of the umbrella chart: its values are
only searched in its own HelmReleases, chart-less patches and values files.

HelmReleases of other charts are never changed. Comments and formatting are preserved via ruamel.yaml
round-tripping. Each file is migrated on its own: values split across layers (Kustomize overlays, several
values files) are not merged, so check the effective values of layered setups after the migration.

Adding a migration:
  1. Create ``charts/<chart>/scripts/migrations/<chart>_<version>.py`` (dashes and dots as underscores,
     e.g. icm_web_1_3_0.py) with the module attributes ``CHART`` (the chart directory name), ``VERSION``,
     ``SUMMARY`` and the function ``migrate(values, label, report, api)``. ``values`` is the values mapping
     of the chart (already resolved for the umbrella chart), ``label`` the path prefix for messages,
     ``report`` the Report and ``api`` this module (helpers such as remove_key, append_comment, CommentedMap).
     Change only attributes that are specific to that chart: values files are not typed, so the function
     also runs on the root of an umbrella values file.
  2. Add fixtures under ``charts/<chart>/scripts/tests/fixtures/<chart>-<version>/<case>/`` (input.yaml and
     expected.yaml; input.yaml only for files that must stay unchanged) and a test module
     ``charts/<chart>/scripts/tests/test_<chart>_<version>.py`` (unique file name, e.g. test_icm_web_1_3_0.py).
  3. Describe the migration in the migration guide of the chart.

Usage:
  python migrate-icm-values.py PATH [PATH ...] [options]

  PATH may be a file or a directory (use -r to recurse). By default, the tool runs
  as a dry-run and only reports what it would change. Use --write to apply.

Options:
  -w, --write            Write changes back to the file(s).
      --backup           With --write, keep a <file>.bak copy of the original.
  -o, --output-suffix S  Instead of in-place, write to <stem><S> (e.g. .migrated.yaml).
  -r, --recursive        Recurse into directories.
      --glob PATTERN     File pattern when scanning directories (default *.y*ml).
      --only ID          Apply only this migration (e.g. icm-web-1.3.0); repeatable.
      --list             List the migrations and exit.
      --charts-dir DIR   Directory with the chart directories (default: the charts directory of this repository).
      --show-diff        Print a unified diff of the changes.
  -v, --verbose          Also report files that were skipped or unchanged.

Exit status: 0 on success, 1 if a migration is invalid or unknown, an input path is missing, a file
cannot be parsed or an output file already exists. Files that cannot be processed are skipped; the
other files are still migrated.
"""
from __future__ import annotations

import argparse
import difflib
import importlib.util
import io
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

try:
    from ruamel.yaml import YAML
    from ruamel.yaml.comments import CommentedMap, CommentedSeq
    from ruamel.yaml.error import CommentMark, YAMLError
    from ruamel.yaml.tokens import CommentToken
except ImportError as import_error:  # pragma: no cover
    raise SystemExit(
        "This tool requires ruamel.yaml. Install it with:\n  python -m pip install ruamel.yaml") from import_error

UMBRELLA_CHART = "icm"
SUB_CHARTS = ("icm-as", "icm-web")      # included by the umbrella chart (values under <chart>:)
STANDALONE_CHARTS = ("icm-job",)       # deployed separately, not part of the umbrella chart
CHARTS = (UMBRELLA_CHART, *SUB_CHARTS, *STANDALONE_CHARTS)


class Report:
    """Collects per-file changes for human-readable output."""

    def __init__(self, label: str):
        self.label = label
        self.maps: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []
        self.warnings: list[str] = []
        self.info: list[str] = []

    def map(self, src: str, dst: str) -> None:
        self.maps.append((src, dst))

    def remove(self, key: str, reason: str) -> None:
        self.removed.append((key, reason))

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def note(self, msg: str) -> None:
        self.info.append(msg)

    @property
    def changed(self) -> bool:
        return bool(self.maps or self.removed)

    def render(self) -> str:
        lines = [f"\n=== {self.label} ==="]
        if not self.changed and not self.warnings:
            lines.append("  no changes")
        for src, dst in self.maps:
            lines.append(f"  moved    {src}  ->  {dst}")
        for key, reason in self.removed:
            lines.append(f"  removed  {key}  ({reason})")
        for msg in self.warnings:
            lines.append(f"  WARNING  {msg}")
        for msg in self.info:
            lines.append(f"  note     {msg}")
        return "\n".join(lines)


# --- comment handling ---------------------------------------------------------
# ruamel.yaml stores the comment lines that follow a key (up to the next key) in a CommentToken of
# that key or of the last leaf of its value if the value is a non-empty map or sequence. The first
# line of the token is the end-of-line comment of the key itself (empty if there is none).

def _comment_holder(container, key):
    """Return (container, key, slot) whose comment token holds the comments that follow `key`."""
    value = container[key]
    if isinstance(value, CommentedMap) and len(value) > 0:
        return _comment_holder(value, list(value)[-1])
    if isinstance(value, CommentedSeq) and len(value) > 0:
        return _comment_holder(value, len(value) - 1)
    return container, key, 0 if isinstance(container, CommentedSeq) else 2


def _get_comment(holder) -> tuple[str, list[str]]:
    """Return (end-of-line comment, following lines) of a comment holder."""
    container, key, slot = holder
    entry = container.ca.items.get(key)
    token = entry[slot] if entry and len(entry) > slot else None
    if token is None or not token.value:
        return "", []
    parts = token.value.split("\n")
    if parts[-1] == "":
        parts.pop()
    return parts[0], parts[1:]


def _set_comment(holder, eol: str, lines: list[str]) -> None:
    container, key, slot = holder
    entry = container.ca.items.get(key)
    if not eol and not lines:
        if entry and len(entry) > slot:
            entry[slot] = None
        return
    text = "\n".join([eol, *lines]) + "\n"
    if entry is None:
        entry = [None, None, None, None]
        container.ca.items[key] = entry
    if entry[slot] is None:
        entry[slot] = CommentToken(text, CommentMark(0), None)
    else:
        entry[slot].value = text


def _drop_stale_comment_block(lines: list[str], stale: re.Pattern) -> list[str]:
    """Drop the comment block at the end of `lines` (up to a blank line) if a line matches `stale`."""
    start = len(lines)
    while start > 0 and lines[start - 1].strip().startswith("#"):
        start -= 1
    block = lines[start:]
    if block and any(stale.search(line) for line in block):
        return lines[:start]
    return lines


def remove_key(node: CommentedMap, key: str, report: Report, label: str, stale: re.Pattern | None = None):
    """Delete `key` from `node` and keep the comments around it.

    The comment block directly above `key` is dropped if a line matches `stale` (it described the
    removed key). Returns (index of the removed key, comment lines that followed it); attach these
    lines to the key that takes its place with append_comment.
    """
    keys = list(node)
    idx = keys.index(key)
    if idx > 0 and stale is not None:
        prev = _comment_holder(node, keys[idx - 1])
        eol, lines = _get_comment(prev)
        _set_comment(prev, eol, _drop_stale_comment_block(lines, stale))
    _, following = _get_comment(_comment_holder(node, key))
    del node[key]
    if idx == 0 and any(line.strip() for line in following):
        report.note(f"comments after {label} could not be kept -- check the result")
        following = []
    return idx, following


def append_comment(node: CommentedMap, key, lines: list[str]) -> None:
    """Append comment lines after `key` (after its whole value) in `node`."""
    if not lines:
        return
    holder = _comment_holder(node, key)
    eol, existing = _get_comment(holder)
    _set_comment(holder, eol, existing + lines)


def is_shared(node) -> bool:
    """Whether `node` carries a YAML anchor, so an in-place change can also affect its aliases."""
    anchor = getattr(node, "anchor", None)
    return getattr(anchor, "value", None) is not None


def is_merged_key(node, key) -> bool:
    """Whether `key` of `node` comes from a YAML merge key (``<<: *base``) instead of `node` itself."""
    return key in node and key not in dict(node.non_merged_items())


def get_path(values, path):
    node = values
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


# --- migrations -------------------------------------------------------------------

class MigrationError(Exception):
    """Invalid or unknown migrations; main() reports it and exits with status 1."""


MIGRATIONS_DIR = Path("scripts") / "migrations"   # per chart, relative to the chart directory
DEFAULT_CHARTS_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Migration:
    chart: str
    version: str
    summary: str
    run: Callable[[CommentedMap, str, Report], None]
    source: Path

    @property
    def id(self) -> str:
        return f"{self.chart}-{self.version}"


def _version_key(version: str):
    return tuple(int(part) for part in re.findall(r"\d+", version))


def load_migrations(charts_dir: Path = DEFAULT_CHARTS_DIR) -> list:
    """Load the migrations of the ICM charts from charts_dir/<chart>/scripts/migrations/*.py.

    Returns them ordered by chart (umbrella first) and version. Raises MigrationError on an invalid migration module.
    """
    api = sys.modules[__name__]
    migrations = []
    for chart in CHARTS:
        for path in sorted((charts_dir / chart / MIGRATIONS_DIR).glob("*.py")):
            spec = importlib.util.spec_from_file_location(f"icm_migration_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            missing = [a for a in ("CHART", "VERSION", "SUMMARY", "migrate") if not hasattr(module, a)]
            if missing:
                raise MigrationError(f"{path}: migration module misses {', '.join(missing)}")
            if chart != module.CHART:
                raise MigrationError(f"{path}: CHART is '{module.CHART}', expected '{chart}'")
            if not re.fullmatch(r"\d+\.\d+\.\d+", str(module.VERSION)):
                raise MigrationError(f"{path}: VERSION '{module.VERSION}' is not a version like 1.3.0")
            migrations.append(Migration(
                chart, str(module.VERSION), str(module.SUMMARY),
                lambda values, label, report, fn=module.migrate: fn(values, label, report, api),
                path,
            ))
    ids = [m.id for m in migrations]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise MigrationError(f"duplicate migration(s): {', '.join(duplicates)}")
    order = {c: i for i, c in enumerate(CHARTS)}
    return sorted(migrations, key=lambda m: (order[m.chart], _version_key(m.version)))


# --- document routing ---------------------------------------------------------------

def _values_locations(values, chart_name, chart: str):
    """Yield (values mapping, label prefix) of `chart` in a values mapping of a document for `chart_name`.

    chart_name is the HelmRelease chart; None means unknown (values file or chart-less patch).
    """
    if not isinstance(values, dict):
        return
    if chart_name in (None, chart):
        yield values, ""
    if chart_name in (None, UMBRELLA_CHART) and chart in SUB_CHARTS:
        sub = values.get(chart)
        if isinstance(sub, dict):
            yield sub, f"{chart}."


def migrate_values(values, report: Report, migrations, chart_name=None, prefix: str = "") -> bool:
    """Apply `migrations` to a values mapping in place. Returns True if anything changed."""
    for migration in migrations:
        for node, label in _values_locations(values, chart_name, migration.chart):
            migration.run(node, prefix + label, report)
    return report.changed


def _chart_name(spec: dict):
    chart = spec.get("chart")
    chart_spec = chart.get("spec") if isinstance(chart, dict) else None
    return chart_spec.get("chart") if isinstance(chart_spec, dict) else None


def migrate_doc(doc, report: Report, migrations) -> bool:
    if not isinstance(doc, dict):
        return False
    if doc.get("kind") != "HelmRelease":
        return migrate_values(doc, report, migrations)
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        report.note("HelmRelease without spec -- skipped")
        return False
    name = _chart_name(spec)
    if name is not None and name not in CHARTS:
        report.note(f"HelmRelease chart is '{name}', not an ICM chart -- skipped")
        return False
    if "valuesFrom" in spec:
        report.warn("spec.valuesFrom present -- external values are NOT migrated by this tool")
    before = len(report.maps) + len(report.removed)
    changed = migrate_values(spec.get("values"), report, migrations, name, prefix="spec.values.")
    if name is None and "chartRef" in spec and len(report.maps) + len(report.removed) > before:
        report.warn("spec.chartRef: the chart is unknown, values were migrated as ICM chart values -- "
                    "check that the referenced chart is an ICM chart")
    return changed


# --- file handling --------------------------------------------------------------

def new_yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 1_000_000          # never wrap long scalars
    # same as yaml.indent(mapping=2, sequence=4, offset=2); indent is a property, which IDEs flag when called
    yaml.map_indent = 2
    yaml.sequence_indent = 4
    yaml.sequence_dash_offset = 2
    yaml.explicit_start = True
    return yaml


def dump_all(yaml: YAML, docs: list) -> str:
    buf = io.StringIO()
    for doc in docs:
        yaml.dump(doc, buf)
    return buf.getvalue()


def _starts_with_doc_marker(text: str) -> bool:
    """Whether the YAML stream starts with an explicit `---` (skipping leading comments/blanks)."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue
        return stripped == "---"
    return False


def _with_pre_doc_comments(original: str, dumped: str) -> str:
    """Re-prepend comment lines that preceded the first `---` (ruamel drops them on round-trip)."""
    head: list[str] = []
    for line in original.splitlines():
        stripped = line.strip()
        if stripped == "---":
            break
        if stripped and not stripped.startswith("#"):
            return dumped
        head.append(line)
    else:
        return dumped
    while head and not head[-1].strip():
        head.pop()
    if not head or dumped.startswith(head[0]):
        return dumped
    return "\n".join(head) + "\n" + dumped


CHANGED, UNCHANGED, FAILED = "changed", "unchanged", "failed"


def process_file(path: Path, args, migrations) -> str:
    """Migrate one file. Returns CHANGED, UNCHANGED or FAILED (not parsable, output file exists)."""
    yaml = new_yaml()
    original = path.read_text(encoding="utf-8")
    try:
        docs = list(yaml.load_all(original))
    except YAMLError as exc:
        print(f"\n=== {path} ===\n  ERROR parsing YAML: {exc}", file=sys.stderr)
        return FAILED

    report = Report(str(path))
    changed = False
    for doc in docs:
        if migrate_doc(doc, report, migrations):
            changed = True

    # Don't inject a leading `---` into a single-doc file that didn't have one.
    if len(docs) <= 1:
        yaml.explicit_start = _starts_with_doc_marker(original)

    if changed or report.warnings or args.verbose:
        print(report.render())
    if not changed:
        return UNCHANGED

    new_text = _with_pre_doc_comments(original, dump_all(yaml, docs))
    if args.show_diff:
        diff = difflib.unified_diff(
            original.splitlines(keepends=True), new_text.splitlines(keepends=True),
            fromfile=str(path), tofile=f"{path} (migrated)",
        )
        sys.stdout.writelines(diff)

    if args.write:
        if args.backup:
            path.with_suffix(path.suffix + ".bak").write_text(original, encoding="utf-8")
        path.write_text(new_text, encoding="utf-8")
        print(f"  written: {path}")
    elif args.output_suffix:
        out = path.with_name(path.stem + args.output_suffix)
        try:
            with out.open("x", encoding="utf-8") as fh:    # never overwrite the input or another file
                fh.write(new_text)
        except FileExistsError:
            print(f"  ERROR output file {out} already exists -- not written", file=sys.stderr)
            return FAILED
        print(f"  written: {out}")
    else:
        print("  dry-run: no files written (use --write or --output-suffix)")
    return CHANGED


def iter_paths(paths: list[str], recursive: bool, glob: str):
    """Yield the files to process: files given directly and the regular files matching `glob` in folders."""
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            yield from sorted(f for f in (p.rglob(glob) if recursive else p.glob(glob)) if f.is_file())
        else:
            yield p


def select_migrations(migrations: list, only: list[str] | None) -> list:
    if not only:
        return list(migrations)
    known = {m.id for m in migrations}
    unknown = [i for i in only if i not in known]
    if unknown:
        raise MigrationError(f"unknown migration(s): {', '.join(unknown)} (see --list)")
    return [m for m in migrations if m.id in only]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Migrate ICM Helm values (icm, icm-as, icm-web, icm-job) to newer chart versions.")
    ap.add_argument("paths", nargs="*", help="files and/or directories")
    ap.add_argument("-w", "--write", action="store_true", help="write changes back in place")
    ap.add_argument("--backup", action="store_true", help="with --write, keep a .bak of the original")
    ap.add_argument("-o", "--output-suffix", help="write to <stem><suffix> instead of in place")
    ap.add_argument("-r", "--recursive", action="store_true", help="recurse into directories")
    ap.add_argument("--glob", default="*.y*ml", help="file pattern for directories (default *.y*ml)")
    ap.add_argument("--only", action="append", metavar="ID",
                    help="apply only this migration (e.g. icm-web-1.3.0); repeatable")
    ap.add_argument("--list", action="store_true", help="list the migrations and exit")
    ap.add_argument("--charts-dir", type=Path, default=DEFAULT_CHARTS_DIR,
                    help="directory with the chart directories (default: the charts directory of this repository)")
    ap.add_argument("--show-diff", action="store_true", help="print a unified diff of changes")
    ap.add_argument("-v", "--verbose", action="store_true", help="also report files that were skipped/unchanged")
    args = ap.parse_args(argv)
    if not args.list and not args.paths:
        ap.error("the following arguments are required: paths")
    try:
        return _run(args)
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run(args) -> int:
    available = load_migrations(args.charts_dir)
    if args.list:
        for m in available:
            print(f"{m.id}: {m.summary}  ({m.source})")
        return 0
    if not available:
        raise MigrationError(f"no migrations found in {args.charts_dir}/<chart>/{MIGRATIONS_DIR} -- "
                             f"run the tool from a checkout or archive of the helm-charts repository")
    migrations = select_migrations(available, args.only)
    missing = [raw for raw in args.paths if not Path(raw).exists()]
    if missing:   # checked before any file is written
        raise MigrationError(f"input path(s) not found: {', '.join(missing)}")

    counts = {CHANGED: 0, UNCHANGED: 0, FAILED: 0}
    for path in iter_paths(args.paths, args.recursive, args.glob):
        counts[process_file(path, args, migrations)] += 1

    total = sum(counts.values())
    print(f"\nSummary: migrated {counts[CHANGED]} of {total} scanned file(s).")
    if counts[FAILED]:
        print(f"error: {counts[FAILED]} file(s) could not be processed, see the errors above", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
