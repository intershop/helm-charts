# Agent Instructions

Instructions for AI coding agents working in this repository.

## Helm Chart Development

All chart changes must follow the architecture decision record **ISH-ADR-0050 - Helm Chart Development**. Intershop employees find it in the internal Confluence (page ID `50395906049`).

If the ADR is not available to you, ask the user for its content before you change a chart.

## Values Migration Scripts

If a chart change requires consumers to change their values (for example a deprecated, renamed, moved or removed value), you **should** also provide a migration that applies this change automatically. A migration does not replace the migration guide (ISH-ADR-0050.7). Describe the migration in the guide, with the commands to run it.

- **ICM charts** (`icm`, `icm-as`, `icm-web`, `icm-job`): add a migration module to the chart that changes, `charts/<chart>/scripts/migrations/<chart>_<version>.py`, with its tests and fixtures in `charts/<chart>/scripts/tests/`. The ICM values migration script `charts/icm/scripts/migrate-icm-values.py` loads and runs it. Follow the steps in the docstring of that script ("Adding a migration"). Add `scripts/` to the `.helmignore` of the chart if it is not there yet. The job server is configured in the `icm-as` values (`job`), so its value changes are `icm-as` migrations. Changes to the job controller chart `icm-job` are `icm-job` migrations.

A migration must be idempotent, preserve comments and formatting and change only values it knows. It must warn about values it cannot migrate instead of guessing. Run the tests before you finish: `python -m pytest charts/icm/scripts/tests charts/<chart>/scripts/tests`.

Skip the migration if the consumer does not have to change values or if the change cannot be derived from the values alone (for example a change that depends on the cluster size). Document the manual steps in the migration guide instead.
