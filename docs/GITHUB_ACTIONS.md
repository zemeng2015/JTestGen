# GitHub Actions Example

JTestGen is still intended to run locally first. Use GitHub Actions only after `doctor` and `scan` work on the target repository.

## Recommended first workflow

Copy [.github/examples/jtestgen-audit.yml](../.github/examples/jtestgen-audit.yml) into the target repository as:

```text
.github/workflows/jtestgen-audit.yml
```

The workflow has two jobs:

- `scan`: runs `java-testgen doctor .` and `java-testgen scan . --top 10`
- `generate`: optionally runs `java-testgen run . --target-class ...` when a class is provided manually

## Required secret

For generation, add this repository secret:

```text
OPENAI_API_KEY
```

The scan job does not call an LLM and does not need an API key.

## Usage guidance

Start with manual `workflow_dispatch`. Do not auto-run generation on every PR until the team agrees on review rules.

Generated tests should be treated as reviewable candidates. Maven success and coverage improvement do not prove business correctness.

### Machine-readable audit of an existing report

After a trusted Maven module produces `target/site/jacoco/jacoco.xml` in the
same clean CI run, the scan can reuse it without Maven, an LLM, or model keys:

```sh
java-testgen scan . --skip-verify --top 3 --json
```

Exit 0 means `targets_found` or `no_targets` **among matched measured classes**,
not that everything in the repository is covered. Exit 1 means invalid input,
unreadable sources, invalid or missing JaCoCo evidence, or no matching measured
classes. The JSON contains a schema version, status, match count, and target
class names with covered/missed line counts. It does not contain logs, source,
or prompts. Keep the result inside the team's CI and associate it with the CI
commit and module. Class/file matching does not establish revision provenance:
produce the report in the same run, not from a previous or cached workspace.
The text-mode command and its exit codes are unchanged.
