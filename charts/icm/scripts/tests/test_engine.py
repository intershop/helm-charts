"""Tests for the engine of the ICM values migration script (charts/icm/scripts/migrate-icm-values.py).

The engine tests use a fake migration in a temporary charts directory, so they do not depend on the
migrations of the charts. The tests of each migration live next to it in
charts/<chart>/scripts/tests/ (e.g. charts/icm-web/scripts/tests/test_icm_web_1_3_0.py).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "migrate-icm-values.py"
REPO_CHARTS = HERE.parents[2]
ARGPARSE_USAGE_ERROR = 2
FILE_MODE = 0o640


def _load_engine():
    spec = importlib.util.spec_from_file_location("migrate_icm_values", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # needed by dataclasses
    spec.loader.exec_module(module)
    return module


engine = _load_engine()

# Fake migration: renames the icm-web key webadapter.oldKey to webadapter.newKey.
FAKE_MIGRATION = '''
CHART = "icm-web"
VERSION = "9.0.0"
SUMMARY = "webadapter.oldKey -> webadapter.newKey"


def migrate(values, label, report, api):
    webadapter = values.get("webadapter") if isinstance(values, dict) else None
    if isinstance(webadapter, api.CommentedMap) and "oldKey" in webadapter:
        idx, _, following = api.remove_key(webadapter, "oldKey", report, label + "webadapter.oldKey")
        webadapter.insert(idx, "newKey", True)
        api.append_comment(webadapter, "newKey", following)
        report.map(label + "webadapter.oldKey", label + "webadapter.newKey")
'''


def _charts_dir(tmp_path: Path, files: dict) -> Path:
    charts = tmp_path / "charts"
    for rel, content in files.items():
        path = charts / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return charts


@pytest.fixture(name="charts")
def fixture_charts(tmp_path):
    return _charts_dir(tmp_path, {"icm-web/scripts/migrations/icm_web_9_0_0.py": FAKE_MIGRATION})


def _run(charts: Path, *args: str) -> int:
    return engine.main(["--charts-dir", str(charts), *args])


def _migrate(text: str, charts: Path):
    yaml = engine.new_yaml()
    yaml.explicit_start = False
    doc = yaml.load(text)
    report = engine.Report("inline")
    engine.migrate_doc(doc, report, engine.load_migrations(charts))
    return engine.dump_all(yaml, [doc]), report


# --- discovery -----------------------------------------------------------------------

def test_load_migrations(charts):
    migrations = engine.load_migrations(charts)
    assert [m.id for m in migrations] == ["icm-web-9.0.0"]
    assert migrations[0].summary == "webadapter.oldKey -> webadapter.newKey"


def test_load_migrations_orders_by_chart_and_version(tmp_path):
    def module(chart, version):
        return (f'CHART = "{chart}"\nVERSION = "{version}"\nSUMMARY = ""\n'
                'def migrate(values, label, report, api):\n    pass\n')
    charts = _charts_dir(tmp_path, {
        "icm-web/scripts/migrations/b.py": module("icm-web", "1.10.0"),
        "icm-web/scripts/migrations/a.py": module("icm-web", "1.9.0"),
        "icm-as/scripts/migrations/c.py": module("icm-as", "5.0.0"),
        "icm/scripts/migrations/d.py": module("icm", "5.0.0"),
        "icm-job/scripts/migrations/e.py": module("icm-job", "2.0.0"),
    })
    assert [m.id for m in engine.load_migrations(charts)] == [
        "icm-5.0.0", "icm-as-5.0.0", "icm-web-1.9.0", "icm-web-1.10.0", "icm-job-2.0.0"]


def test_load_migrations_ignores_other_charts(tmp_path):
    charts = _charts_dir(tmp_path, {"pwa/scripts/migrations/x.py": "raise RuntimeError('must not be loaded')"})
    assert engine.load_migrations(charts) == []


@pytest.mark.parametrize(("content", "error"), [
    ('CHART = "icm-web"\nVERSION = "9.0.0"\nSUMMARY = ""\n', "misses migrate"),
    ('CHART = "icm-as"\nVERSION = "9.0.0"\nSUMMARY = ""\ndef migrate(v, l, r, a):\n    pass\n', "expected 'icm-web'"),
    ('CHART = "icm-web"\nVERSION = "9.0"\nSUMMARY = ""\ndef migrate(v, l, r, a):\n    pass\n', "not a version"),
])
def test_load_migrations_rejects_invalid_module(tmp_path, content, error):
    charts = _charts_dir(tmp_path, {"icm-web/scripts/migrations/bad.py": content})
    with pytest.raises(engine.MigrationError, match=error):
        engine.load_migrations(charts)


def test_load_migrations_rejects_duplicates(tmp_path):
    charts = _charts_dir(tmp_path, {
        "icm-web/scripts/migrations/a.py": FAKE_MIGRATION,
        "icm-web/scripts/migrations/b.py": FAKE_MIGRATION,
    })
    with pytest.raises(engine.MigrationError, match="duplicate migration"):
        engine.load_migrations(charts)


def test_repository_migrations_are_valid_and_have_fixtures():
    migrations = engine.load_migrations(REPO_CHARTS)
    assert migrations, "no migrations found in the repository"
    for m in migrations:
        fixtures = REPO_CHARTS / m.chart / "scripts" / "tests" / "fixtures" / m.id
        assert any(fixtures.glob("*/expected.yaml")), f"{m.id}: no fixtures with expected.yaml in {fixtures}"


def test_repository_fixture_dirs_belong_to_migrations():
    ids = {m.id for m in engine.load_migrations(REPO_CHARTS)}
    for chart in engine.CHARTS:
        fixtures = REPO_CHARTS / chart / "scripts" / "tests" / "fixtures"
        if fixtures.is_dir():
            names = {d.name for d in fixtures.iterdir() if d.is_dir() and not d.name.startswith(".")}
            assert names <= ids, f"fixtures without migration in {fixtures}: {sorted(names - ids)}"


# --- routing ---------------------------------------------------------------------------

VALUES = "webadapter:\n  oldKey: true\n"


def test_values_file(charts):
    out, report = _migrate(VALUES, charts)
    assert out == "webadapter:\n  newKey: true\n"
    assert report.changed


def test_umbrella_values_file(charts):
    out, _ = _migrate("icm-web:\n  " + VALUES.replace("\n  ", "\n    "), charts)
    assert out == "icm-web:\n  webadapter:\n    newKey: true\n"


@pytest.mark.parametrize(("chart", "values", "changed"), [
    ("icm-web", VALUES, True),
    ("icm", "icm-web:\n  " + VALUES.replace("\n  ", "\n    "), True),
    ("icm", VALUES, False),                                     # umbrella: icm-web values only under icm-web
    ("icm-web", "icm-web:\n  " + VALUES.replace("\n  ", "\n    "), False),
    ("icm-as", VALUES, False),                                  # other ICM chart
    ("other-chart", VALUES, False),                             # not an ICM chart
])
def test_helmrelease_routing(charts, chart, values, changed):
    indented = "".join(f"    {line}\n" for line in values.splitlines())
    text = f"kind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: {chart}\n  values:\n{indented}"
    out, report = _migrate(text, charts)
    assert report.changed is changed
    assert ("newKey" in out) is changed


# Fake icm-job migration: renames the icm-job key controller.oldKey to controller.newKey.
FAKE_JOB_MIGRATION = FAKE_MIGRATION.replace('"icm-web"', '"icm-job"').replace("webadapter", "controller")


@pytest.fixture(name="job_charts")
def fixture_job_charts(tmp_path):
    return _charts_dir(tmp_path, {"icm-job/scripts/migrations/icm_job_9_0_0.py": FAKE_JOB_MIGRATION})


JOB_VALUES = "controller:\n  oldKey: true\n"


@pytest.mark.parametrize(("chart", "values", "changed"), [
    ("icm-job", JOB_VALUES, True),
    (None, JOB_VALUES, True),                                   # chart-less patch
    ("icm", "icm-job:\n  " + JOB_VALUES.replace("\n  ", "\n    "), False),   # not part of the umbrella chart
    ("icm-as", JOB_VALUES, False),
])
def test_icm_job_helmrelease_routing(job_charts, chart, values, changed):
    indented = "".join(f"    {line}\n" for line in values.splitlines())
    chart_spec = f"  chart:\n    spec:\n      chart: {chart}\n" if chart else ""
    text = f"kind: HelmRelease\nspec:\n{chart_spec}  values:\n{indented}"
    out, report = _migrate(text, job_charts)
    assert report.changed is changed
    assert ("newKey" in out) is changed


def test_icm_job_values_file(job_charts):
    out, _ = _migrate(JOB_VALUES, job_charts)
    assert out == "controller:\n  newKey: true\n"


def test_chart_less_helmrelease_patch(charts):
    text = "kind: HelmRelease\nspec:\n  values:\n    icm-web:\n      webadapter:\n        oldKey: true\n"
    out, report = _migrate(text, charts)
    assert report.changed
    assert "newKey: true" in out


def test_chart_ref_is_migrated_with_warning(charts):
    text = ("kind: HelmRelease\nspec:\n  chartRef:\n    kind: OCIRepository\n    name: icm-web\n"
            "  values:\n    webadapter:\n      oldKey: true\n")
    out, report = _migrate(text, charts)
    assert "newKey: true" in out
    assert any("spec.chartRef" in w for w in report.warnings)


def test_chart_ref_without_changes_has_no_warning(charts):
    text = "kind: HelmRelease\nspec:\n  chartRef:\n    kind: OCIRepository\n    name: other\n  values:\n    a: 1\n"
    _, report = _migrate(text, charts)
    assert not report.warnings


def test_values_from_is_reported(charts):
    text = ("kind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: icm\n"
            "  valuesFrom:\n    - kind: ConfigMap\n      name: x\n")
    _, report = _migrate(text, charts)
    assert any("valuesFrom" in w for w in report.warnings)


# --- comment helpers -------------------------------------------------------------------

def test_remove_key_keeps_comments(charts):
    text = "webadapter:\n  a: 1 # eol a\n  # about old\n  oldKey: true # eol old\n  # before b\n  b: 2\n"
    out, _ = _migrate(text, charts)
    assert out == "webadapter:\n  a: 1 # eol a\n  # about old\n  newKey: true\n  # before b\n  b: 2\n"


def test_remove_key_drops_stale_comment_block():
    yaml = engine.new_yaml()
    doc = yaml.load("a: 1\n# old key is deprecated\nold: true\nb: 2\n")
    idx, eol, following = engine.remove_key(doc, "old", engine.Report("x"), "old",
                                            stale=engine.re.compile("deprecated"))
    assert (idx, eol, following) == (1, "", [])
    yaml.explicit_start = False
    assert engine.dump_all(yaml, [doc]) == "a: 1\nb: 2\n"


def test_remove_key_returns_eol_and_moves_comments_of_first_key():
    yaml = engine.new_yaml()
    yaml.explicit_start = False
    doc = yaml.load("old: true # why\n# about next\nnext: 1\n")
    idx, eol, following = engine.remove_key(doc, "old", engine.Report("x"), "old")
    assert (idx, eol, following) == (0, "# why", [])
    assert engine.dump_all(yaml, [doc]) == "# about next\nnext: 1\n"


def test_remove_key_drops_stale_eol():
    yaml = engine.new_yaml()
    doc = yaml.load("a: 1\nold: true # deprecated\n")
    _, eol, _ = engine.remove_key(doc, "old", engine.Report("x"), "old", stale=engine.re.compile("deprecated"))
    assert eol == ""


# --- shared values --------------------------------------------------------------------

def test_parent_anchor_is_not_changed(charts):
    text = "icm-web: &w\n  webadapter:\n    oldKey: true\nother: *w\n"
    out, report = _migrate(text, charts)
    assert out == text
    assert not report.changed
    assert any("anchor, alias or merge key" in w for w in report.warnings)


def test_helmrelease_values_with_merge_key_are_not_changed(charts):
    text = ("defaults: &d\n  oldKey: true\nkind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: icm-web\n"
            "  values:\n    <<: *d\n    webadapter:\n      oldKey: true\n")
    out, report = _migrate(text, charts)
    assert out == text
    assert any("anchor, alias or merge key" in w for w in report.warnings)


def test_shared_values_without_changes_have_no_warning(charts):
    text = "icm-web: &w\n  webadapter:\n    other: 1\nother: *w\n"
    _, report = _migrate(text, charts)
    assert not report.warnings


def test_chart_path_of_git_repository_source(charts):
    text = ("kind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: ./charts/icm-web\n"
            "      sourceRef:\n        kind: GitRepository\n        name: helm-charts\n"
            "  values:\n    webadapter:\n      oldKey: true\n")
    out, report = _migrate(text, charts)
    assert report.changed
    assert "newKey: true" in out


def test_chart_path_of_other_chart_is_skipped(charts):
    text = ("kind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: ./charts/other\n"
            "  values:\n    webadapter:\n      oldKey: true\n")
    out, report = _migrate(text, charts)
    assert out == text
    assert not report.changed


# --- CLI -------------------------------------------------------------------------------

def test_list(charts, capsys):
    assert _run(charts, "--list") == 0
    assert "icm-web-9.0.0: webadapter.oldKey -> webadapter.newKey" in capsys.readouterr().out


def test_only_unknown_migration(charts, capsys):
    assert _run(charts, "--only", "icm-web-0.0.0", "values.yaml") == 1
    assert "error: unknown migration(s): icm-web-0.0.0" in capsys.readouterr().err


def test_no_migrations_found(tmp_path, capsys):
    assert _run(tmp_path, str(tmp_path)) == 1
    assert "error: no migrations found" in capsys.readouterr().err


def test_invalid_migration_module_is_reported(tmp_path, capsys):
    charts = _charts_dir(tmp_path, {"icm-web/scripts/migrations/bad.py": 'CHART = "icm-web"\n'})
    assert _run(charts, "--list") == 1
    assert "migration module misses" in capsys.readouterr().err


def test_paths_are_required(charts):
    with pytest.raises(SystemExit) as exc:
        _run(charts)
    assert exc.value.code == ARGPARSE_USAGE_ERROR


def test_write_and_output_suffix_are_exclusive(charts, tmp_path):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        _run(charts, str(values), "--write", "--output-suffix", ".migrated.yaml")
    assert exc.value.code == ARGPARSE_USAGE_ERROR
    assert values.read_text(encoding="utf-8") == VALUES
    assert not (tmp_path / "values.migrated.yaml").exists()


def test_existing_backup_is_kept_and_input_unchanged(charts, tmp_path, capsys):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    backup = tmp_path / "values.yaml.bak"
    backup.write_text("first backup\n", encoding="utf-8")
    assert _run(charts, str(values), "--write", "--backup") == 1
    assert "backup file" in capsys.readouterr().err
    assert backup.read_text(encoding="utf-8") == "first backup\n"
    assert values.read_text(encoding="utf-8") == VALUES


def test_line_endings_and_backup_bytes_are_kept(charts, tmp_path):
    values = tmp_path / "values.yaml"
    original = VALUES.replace("\n", "\r\n").encode("utf-8")
    values.write_bytes(original)
    assert _run(charts, str(values), "--write", "--backup") == 0
    assert values.read_bytes() == b"webadapter:\r\n  newKey: true\r\n"
    assert (tmp_path / "values.yaml.bak").read_bytes() == original


def test_write_keeps_permissions_and_symlinks(charts, tmp_path):
    target = tmp_path / "values.yaml"
    target.write_text(VALUES, encoding="utf-8")
    target.chmod(FILE_MODE)
    link = tmp_path / "link.yaml"
    link.symlink_to(target)
    assert _run(charts, str(link), "--write") == 0
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"
    assert target.stat().st_mode & 0o777 == FILE_MODE
    assert not list(tmp_path.glob(".*.tmp"))


def test_undecodable_file_fails_but_other_files_are_migrated(charts, tmp_path, capsys):
    (tmp_path / "a.yaml").write_bytes(b"a: \xff\n")
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    assert _run(charts, str(tmp_path), "--write") == 1
    assert "UnicodeDecodeError" in capsys.readouterr().err
    assert values.read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"


def test_dry_run_write_backup_output_suffix(charts, tmp_path):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")

    assert _run(charts, str(values)) == 0
    assert values.read_text(encoding="utf-8") == VALUES

    assert _run(charts, str(values), "--output-suffix", ".migrated.yaml") == 0
    assert (tmp_path / "values.migrated.yaml").read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"
    assert values.read_text(encoding="utf-8") == VALUES

    assert _run(charts, str(values), "--write", "--backup") == 0
    assert values.read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"
    assert (tmp_path / "values.yaml.bak").read_text(encoding="utf-8") == VALUES


def test_invalid_yaml_fails_but_other_files_are_migrated(charts, tmp_path, capsys):
    broken = tmp_path / "broken.yaml"
    broken.write_text("webadapter: [unclosed\n", encoding="utf-8")
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    assert _run(charts, str(tmp_path), "--write") == 1
    err = capsys.readouterr().err
    assert "ERROR parsing YAML" in err
    assert "1 file(s) could not be processed" in err
    assert broken.read_text(encoding="utf-8") == "webadapter: [unclosed\n"
    assert values.read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"


def test_output_suffix_never_overwrites_the_input(charts, tmp_path, capsys):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    assert _run(charts, str(values), "--output-suffix", ".yaml") == 1
    assert "already exists" in capsys.readouterr().err
    assert values.read_text(encoding="utf-8") == VALUES


def test_output_suffix_never_overwrites_an_existing_file(charts, tmp_path):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    existing = tmp_path / "values.migrated.yaml"
    existing.write_text("keep: me\n", encoding="utf-8")
    assert _run(charts, str(values), "--output-suffix", ".migrated.yaml") == 1
    assert existing.read_text(encoding="utf-8") == "keep: me\n"


def test_directories_matching_the_glob_are_skipped(charts, tmp_path):
    (tmp_path / "nested.yaml").mkdir()
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    assert _run(charts, str(tmp_path), "-r", "--write") == 0
    assert values.read_text(encoding="utf-8") == "webadapter:\n  newKey: true\n"


def test_missing_input_path_fails_before_writing(charts, tmp_path, capsys):
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    assert _run(charts, str(values), str(tmp_path / "typo.yaml"), "--write") == 1
    assert "input path(s) not found" in capsys.readouterr().err
    assert values.read_text(encoding="utf-8") == VALUES


def test_recursive_directory_scan_keeps_doc_markers_and_pre_doc_comments(charts, tmp_path):
    tree = tmp_path / "env" / "sub"
    tree.mkdir(parents=True)
    multi = tree / "release.yaml"
    multi.write_text("# header\n---\nkind: ConfigMap\n---\n" + VALUES, encoding="utf-8")
    assert _run(charts, str(tmp_path / "env"), "-r", "--write") == 0
    assert multi.read_text(encoding="utf-8") == "# header\n---\nkind: ConfigMap\n---\nwebadapter:\n  newKey: true\n"
