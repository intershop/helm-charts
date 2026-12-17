"""icm-web 1.3.0: webadapter.schedulePodsPreferredEvenlyAcrossNodes -> webadapter.podAntiAffinity.

Loaded by charts/icm/scripts/migrate-icm-values.py. Described in charts/icm-web/docs/migrate-to-1.3.0.asciidoc:

  * schedulePodsPreferredEvenlyAcrossNodes: false -> podAntiAffinity.enabled: false
    (the deprecated false disabled the anti-affinity regardless of podAntiAffinity.enabled)
  * schedulePodsPreferredEvenlyAcrossNodes: true  -> removed (no effect since 1.3.0)
  * any other value (e.g. a quoted "false" or a Flux substitution) -> left unchanged, with a warning
  * webadapter or podAntiAffinity in a YAML anchor, alias or merge key -> left unchanged, with a warning
    (an in-place change would also change the other places sharing them, e.g. icm-as.podAntiAffinity)
  * the end-of-line comment of a replaced false moves to podAntiAffinity.enabled
"""
import re

CHART = "icm-web"
VERSION = "1.3.0"
SUMMARY = "webadapter.schedulePodsPreferredEvenlyAcrossNodes -> webadapter.podAntiAffinity"

DEPRECATED_KEY = "schedulePodsPreferredEvenlyAcrossNodes"
ANTI_AFFINITY = "podAntiAffinity"
# comment lines above the deprecated attribute that describe it (dropped together with it)
STALE_COMMENT = re.compile(r"schedulePods|evenly|anti-?affinity|deprecated", re.IGNORECASE)


def migrate(values, label, report, api):
    """Migrate the icm-web values `values` in place (see the module docstring)."""
    webadapter = values.get("webadapter") if isinstance(values, dict) else None
    if not isinstance(webadapter, api.CommentedMap):
        return
    label = f"{label}webadapter"
    if DEPRECATED_KEY in webadapter:
        _migrate_deprecated(webadapter, label, report, api)


def _migrate_deprecated(webadapter, label, report, api) -> None:
    """Replace the deprecated attribute or warn and leave it unchanged."""
    old = f"{label}.{DEPRECATED_KEY}"
    if api.is_shared_or_merged(webadapter):
        report.warn(f"{label} is part of a YAML anchor, alias or merge key -- {DEPRECATED_KEY} left unchanged, "
                    f"migrate it manually")
        return
    value = webadapter[DEPRECATED_KEY]
    if value is True:
        idx, _, following = api.remove_key(webadapter, DEPRECATED_KEY, report, old, stale=STALE_COMMENT)
        if following:
            api.append_comment(webadapter, list(webadapter)[idx - 1], following)
        report.remove(f"{old}: true", "no effect since icm-web 1.3.0")
        return
    if value is not False:
        report.warn(f"{old} is {value!r}, not a boolean -- left unchanged; replace it manually "
                    f"with {label}.{ANTI_AFFINITY}.enabled (see charts/icm-web/docs/migrate-to-1.3.0.asciidoc)")
        return
    config = webadapter.get(ANTI_AFFINITY)
    if config is not None and not isinstance(config, api.CommentedMap):
        report.warn(f"{label}.{ANTI_AFFINITY} is not a mapping -- {old} left unchanged, migrate it manually")
        return
    if config is not None and api.is_shared_or_merged(config):
        report.warn(f"{label}.{ANTI_AFFINITY} is a YAML anchor or alias shared with other values -- "
                    f"{old} left unchanged, migrate it manually")
        return
    if isinstance(config, api.CommentedMap) and config.get("enabled") is True:
        report.warn(f"{label}.{ANTI_AFFINITY}.enabled: true was overridden by {old}: false; "
                    f"set to false to keep the pod anti-affinity disabled")
    idx, eol, following = api.remove_key(webadapter, DEPRECATED_KEY, report, old, stale=STALE_COMMENT,
                                         replaced=config is None)
    if config is None:
        config = api.CommentedMap([("enabled", False)])
        webadapter.insert(idx, ANTI_AFFINITY, config)
        api.set_eol_comment(config, "enabled", eol)
        api.append_comment(webadapter, ANTI_AFFINITY, following)
    else:
        if "enabled" in config:
            config["enabled"] = False
        else:
            config.insert(0, "enabled", False)
        api.set_eol_comment(config, "enabled", eol)
        if following:
            api.append_comment(webadapter, list(webadapter)[idx - 1] if idx > 0 else ANTI_AFFINITY, following)
    report.map(f"{old}: false", f"{label}.{ANTI_AFFINITY}.enabled: false")
