"""icm-web 1.3.0: webadapter.schedulePodsPreferredEvenlyAcrossNodes -> webadapter.podAntiAffinity.

Loaded by charts/icm/scripts/migrate-icm-values.py. Described in charts/icm-web/docs/migrate-to-1.3.0.asciidoc:

  * schedulePodsPreferredEvenlyAcrossNodes: false -> podAntiAffinity.enabled: false
    (the deprecated false disabled the anti-affinity regardless of podAntiAffinity.enabled)
  * schedulePodsPreferredEvenlyAcrossNodes: true  -> removed (no effect since 1.3.0)
  * any other value (e.g. a quoted "false" or a Flux substitution) -> left unchanged, with a warning

The migration also reports where the anti-affinity stays enabled without an explicit
podAntiAffinity.required: as of 1.3.0, the default is the required (hard) rule.
"""
import re

CHART = "icm-web"
VERSION = "1.3.0"
SUMMARY = "webadapter.schedulePodsPreferredEvenlyAcrossNodes -> webadapter.podAntiAffinity"

DEPRECATED_KEY = "schedulePodsPreferredEvenlyAcrossNodes"
ANTI_AFFINITY = "podAntiAffinity"
# comment lines above the deprecated attribute that describe it (dropped together with it)
STALE_COMMENT = re.compile(r"schedulePods|evenly|anti-?affinity|deprecated", re.IGNORECASE)


def _anti_affinity_enabled(webadapter: dict) -> bool:
    config = webadapter.get(ANTI_AFFINITY)
    if not isinstance(config, dict):
        return True
    return config.get("enabled", True) is not False


def migrate(values, label, report, api):
    """Migrate the icm-web values `values` in place (see the module docstring)."""
    webadapter = values.get("webadapter") if isinstance(values, dict) else None
    if not isinstance(webadapter, api.CommentedMap):
        return
    label = f"{label}webadapter"
    if DEPRECATED_KEY in webadapter and not _migrate_deprecated(webadapter, label, report, api):
        return
    _report_required_default(webadapter, label, report)


def _migrate_deprecated(webadapter, label, report, api) -> bool:
    """Replace the deprecated attribute. Returns False if it was left unchanged."""
    old = f"{label}.{DEPRECATED_KEY}"
    value = webadapter[DEPRECATED_KEY]
    if value is True:
        idx, following = api.remove_key(webadapter, DEPRECATED_KEY, report, old, STALE_COMMENT)
        if following:
            api.append_comment(webadapter, list(webadapter)[idx - 1], following)
        report.remove(f"{old}: true", "no effect since icm-web 1.3.0")
        return True
    if value is not False:
        report.warn(f"{old} is {value!r}, not a boolean -- left unchanged; replace it manually "
                    f"with {label}.{ANTI_AFFINITY}.enabled (see charts/icm-web/docs/migrate-to-1.3.0.asciidoc)")
        return False
    config = webadapter.get(ANTI_AFFINITY)
    if config is not None and not isinstance(config, api.CommentedMap):
        report.warn(f"{label}.{ANTI_AFFINITY} is not a mapping -- {old} left unchanged, migrate it manually")
        return False
    if isinstance(config, api.CommentedMap) and config.get("enabled") is True:
        report.warn(f"{label}.{ANTI_AFFINITY}.enabled: true was overridden by {old}: false; "
                    f"set to false to keep the pod anti-affinity disabled")
    idx, following = api.remove_key(webadapter, DEPRECATED_KEY, report, old, STALE_COMMENT)
    if config is None:
        webadapter.insert(idx, ANTI_AFFINITY, api.CommentedMap([("enabled", False)]))
        api.append_comment(webadapter, ANTI_AFFINITY, following)
    else:
        if "enabled" in config:
            config["enabled"] = False
        else:
            config.insert(0, "enabled", False)
        if following:
            api.append_comment(webadapter, list(webadapter)[idx - 1], following)
    report.map(f"{old}: false", f"{label}.{ANTI_AFFINITY}.enabled: false")
    return True


def _report_required_default(webadapter, label, report) -> None:
    """Report where the anti-affinity stays enabled without an explicit required (new default: true)."""
    if not _anti_affinity_enabled(webadapter):
        return
    config = webadapter.get(ANTI_AFFINITY)
    if not (isinstance(config, dict) and "required" in config):
        report.note(f"{label}.{ANTI_AFFINITY}.required is not set: icm-web 1.3.0 uses the required (hard) "
                    f"rule by default, which needs at least webadapter.replicaCount + 1 suitable nodes for a "
                    f"rolling update; on clusters with fewer nodes (e.g. non-production clusters) set "
                    f"{label}.{ANTI_AFFINITY}.required: false")
