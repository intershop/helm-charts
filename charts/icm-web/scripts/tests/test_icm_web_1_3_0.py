"""Tests for the icm-web 1.3.0 migration (charts/icm-web/scripts/migrations/icm_web_1_3_0.py).

The migration runs through the ICM values migration script (charts/icm/scripts/migrate-icm-values.py).
Each fixture case in fixtures/icm-web-1.3.0/<case>/ pairs an input with its expected output; cases
without expected.yaml must stay unchanged. The assertions compare the rendered text, so they also
cover the handling of comments and formatting.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2] / "icm" / "scripts" / "migrate-icm-values.py"
MIGRATION_ID = "icm-web-1.3.0"
FIXTURES = HERE / "fixtures" / MIGRATION_ID


def _load_engine():
    spec = importlib.util.spec_from_file_location("migrate_icm_values", ENGINE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # needed by dataclasses
    spec.loader.exec_module(module)
    return module


engine = _load_engine()
MIGRATIONS = [m for m in engine.load_migrations() if m.id == MIGRATION_ID]
CASES = sorted(p.parent for p in FIXTURES.glob("*/input.yaml"))
CHANGED = [c for c in CASES if (c / "expected.yaml").exists()]
UNCHANGED = [c for c in CASES if not (c / "expected.yaml").exists()]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run(tmp_path: Path, case: Path, *extra: str) -> Path:
    target = tmp_path / "input.yaml"
    shutil.copy(case / "input.yaml", target)
    assert engine.main([str(target), "--only", MIGRATION_ID, *extra]) == 0
    return target


def _migrate_text(text: str):
    yaml = engine.new_yaml()
    yaml.explicit_start = False
    doc = yaml.load(text)
    report = engine.Report("inline")
    engine.migrate_doc(doc, report, MIGRATIONS)
    return engine.dump_all(yaml, [doc]), report


def test_migration_is_registered():
    assert len(MIGRATIONS) == 1


@pytest.mark.parametrize("case", CHANGED, ids=lambda c: c.name)
def test_fixture_migration(tmp_path, case):
    target = _run(tmp_path, case, "--write")
    assert _read(target) == _read(case / "expected.yaml")


@pytest.mark.parametrize("case", CHANGED, ids=lambda c: c.name)
def test_migration_is_idempotent(tmp_path, case):
    target = tmp_path / "input.yaml"
    shutil.copy(case / "expected.yaml", target)
    engine.main([str(target), "--only", MIGRATION_ID, "--write"])
    assert _read(target) == _read(case / "expected.yaml")


@pytest.mark.parametrize("case", UNCHANGED, ids=lambda c: c.name)
def test_fixture_unchanged(tmp_path, case):
    target = _run(tmp_path, case, "--write")
    assert _read(target) == _read(case / "input.yaml")


def test_recursive_directory_scan(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "fixtures")
    assert engine.main([str(tmp_path / "fixtures"), "-r", "--write", "--only", MIGRATION_ID]) == 0
    for case in CHANGED:
        assert _read(tmp_path / "fixtures" / case.name / "input.yaml") == _read(case / "expected.yaml")


def test_overridden_enabled_is_reported():
    _, report = _migrate_text(_read(FIXTURES / "flux-icm-web" / "input.yaml"))
    assert any("enabled: true was overridden" in w for w in report.warnings)


def test_non_boolean_is_reported():
    _, report = _migrate_text(_read(FIXTURES / "non-boolean" / "input.yaml"))
    assert not report.changed
    assert any("not a boolean" in w for w in report.warnings)


def test_removes_deprecated_true():
    text, report = _migrate_text("webadapter:\n  schedulePodsPreferredEvenlyAcrossNodes: true\n  replicaCount: 2\n")
    assert text == "webadapter:\n  replicaCount: 2\n"
    assert report.changed


def test_unrelated_comment_above_is_kept():
    text, _ = _migrate_text(
        "webadapter:\n  replicaCount: 2\n  # keep me\n  schedulePodsPreferredEvenlyAcrossNodes: false\n")
    assert text == "webadapter:\n  replicaCount: 2\n  # keep me\n  podAntiAffinity:\n    enabled: false\n"


def test_sub_chart_values_are_not_migrated_in_icm_as_release():
    text = ("kind: HelmRelease\nspec:\n  chart:\n    spec:\n      chart: icm-as\n  values:\n"
            "    webadapter:\n      schedulePodsPreferredEvenlyAcrossNodes: false\n")
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed


def test_unchanged_file_is_not_reported(tmp_path, capsys):
    values = tmp_path / "values.yaml"
    values.write_text("webadapter:\n  replicaCount: 2\n", encoding="utf-8")
    assert engine.main([str(values), "--only", MIGRATION_ID]) == 0
    assert "WARNING" not in capsys.readouterr().out
    assert values.read_text(encoding="utf-8") == "webadapter:\n  replicaCount: 2\n"


def test_shared_anti_affinity_mapping_is_not_changed():
    text = ("icm-as:\n  podAntiAffinity: &paa\n    enabled: true\n"
            "icm-web:\n  webadapter:\n    schedulePodsPreferredEvenlyAcrossNodes: false\n    podAntiAffinity: *paa\n")
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed
    assert any("shared with other values" in w for w in report.warnings)


def test_local_override_of_merged_key_is_not_changed():
    text = ("defaults: &d\n  schedulePodsPreferredEvenlyAcrossNodes: false\n"
            "webadapter:\n  <<: *d\n  schedulePodsPreferredEvenlyAcrossNodes: true\n")
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed
    assert any("merge key" in w for w in report.warnings)


def test_inherited_anti_affinity_is_not_changed():
    text = ("defaults: &d\n  podAntiAffinity:\n    enabled: true\n"
            "webadapter:\n  <<: *d\n  schedulePodsPreferredEvenlyAcrossNodes: false\n")
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed


def test_comments_of_replaced_first_key_are_kept():
    text = ("webadapter:\n  schedulePodsPreferredEvenlyAcrossNodes: false # single-node test cluster\n"
            "  # about replicas\n  replicaCount: 1\n")
    out, _ = _migrate_text(text)
    assert out == ("webadapter:\n  podAntiAffinity:\n    enabled: false # single-node test cluster\n"
                   "  # about replicas\n  replicaCount: 1\n")


def test_comments_of_removed_first_key_are_kept():
    text = "webadapter:\n  schedulePodsPreferredEvenlyAcrossNodes: true\n  # about replicas\n  replicaCount: 1\n"
    out, _ = _migrate_text(text)
    assert out == "webadapter:\n  # about replicas\n  replicaCount: 1\n"


def test_deprecated_key_from_merge_key_is_not_changed():
    text = "base: &b\n  schedulePodsPreferredEvenlyAcrossNodes: false\nwebadapter:\n  <<: *b\n  replicaCount: 2\n"
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed
    assert any("anchor, alias or merge key" in w for w in report.warnings)


def test_shared_webadapter_mapping_is_not_changed():
    text = "a: &wa\n  schedulePodsPreferredEvenlyAcrossNodes: true\nwebadapter: *wa\n"
    out, report = _migrate_text(text)
    assert out == text
    assert not report.changed
