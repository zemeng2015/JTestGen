# Target repository to draft PR

`contribute` clones a GitHub repository into a **new** workspace, runs the existing
generation/repair workflow, and prepares a verifiable contribution manifest.
It never modifies your existing checkout. Publishing is explicit and always creates
a draft PR; it never merges or force-pushes.

```sh
java-testgen contribute owner/repo --workspace ./contribution-001 \
  --target-class example.Target --jacoco --target-coverage 0

# Review repo/ changes, contribution.json, pr-summary.md and local run evidence.
java-testgen publish ./contribution-001/contribution.json
```

For an unattended end-to-end run, append `--create-pr` to `contribute`. This is
authorization to create a fork, local commit, remote branch and public draft PR.
Review the target repository's contribution and AI policies before doing so.
Maven executes the target repository's build plugins; use repositories you trust
and an appropriately isolated environment.

## Prerequisites and scope

- Python 3.10+, Git, the target project's JDK and Maven, and a working generator.
- For publishing, GitHub CLI (`gh`) authenticated with repository/fork/PR access,
  Git credentials configured for HTTPS pushing, and Git commit name/email.
- Default generation uses the existing OpenAI-compatible API environment.
  `--generator codex` uses the locally authenticated Codex CLI instead.
- Input is `owner/repo` or a credential-free `https://github.com/owner/repo` URL.
- Only one target and one Maven module are supported. Use `--module core` to
  select a repository-relative module with its own `pom.xml`; reactor dependency
  resolution and cross-module coverage aggregation are not automated.
- The project must produce `target/site/jacoco/jacoco.xml`. `--jacoco` explicitly
  invokes pinned JaCoCo 0.8.14 `prepare-agent`, then `verify`, then `report` without
  changing a POM. Project-specific incompatible plugins still need resolution.
- `--target-coverage` is the existing **project** line-coverage threshold. Setting
  it to zero does not disable contribution quality gates: target coverage must
  strictly improve, project coverage cannot regress, all checks must pass.
- Default suffix is `JTestGenTest`; choose another `--test-suffix` if it collides
  with an existing test. Existing test files are not overwritten by this mode.
- No external dependency is added. `run` also accepts `--generator` and `--jacoco`
  and requires valid measured coverage before reporting success. `scan` and
  `doctor` retain their existing behavior.

## Evidence and publication gates

The workspace contains `repo/`, `contribution.json`, and `pr-summary.md`.
Local prompts, Maven output, revisions, and report files stay under the selected
project's `.jtestgen/runs/`; they are never staged or included in PR text.

The manifest binds repository origin, base SHA/branch, selected module, provider,
requested/resolved model, report SHA-256, and generated Java file SHA-256. Publish
checks all of them against the checkout. It requires successful baseline,
generated-test and final verification, measurable target improvement, and a diff
containing exactly the verified Java test file. Extra source/configuration changes,
staged files outside that test, changed tests/reports and unexpected HEAD commits
block publishing. After editing tests, prepare a new verified run.

The public summary reports measured coverage, base commit, module, verification
commands, repair count and AI provenance. Commands normalize the Maven executable
and explicitly label their redacted outline, omitting extra local arguments to avoid leaking paths or secrets. It explicitly
calls for human review and does not claim semantic correctness or acceptance.
Editing `pr-summary.md` does not override this generated summary: publishing
regenerates it from the bound report.

Publishing uses the authenticated user's fork, validates its upstream parent,
pushes the recorded commit without force, and creates a draft PR. Receipts are
saved back to the manifest. Retry `publish` after an uncertain network response:
it checks for an existing PR on the same head branch and commit before creating
anything. A closed/merged PR or changed head is refused, not duplicated. A
manually changed local branch/commit may require a new preparation. Failed
preparation retains a failure manifest and any local run artifacts; select a
new workspace for the next attempt.

The manifest guards accidental changes; it is not a signature or a security
boundary against someone who can edit both the checkout and manifest.

## Validation

Run `python -m unittest discover -s tests`. Publication tests use real temporary
Git repositories for diff/index/hash/commit checks and mock all network actions.
They verify refusal of tampered tests/reports, production changes, coverage
regressions, skipped tests, unsafe repository/module names, plus recovery from a
PR successfully created remotely whose response was lost. No test pushes or
opens a live PR.

Contribution mode clears only the known JaCoCo XML/exec evidence files before
baseline and final checks, matching Surefire reports before each generated-test
check, and Surefire reports before final verification. It requires fresh,
non-skipped executed test cases, including the generated class in the final suite.
Both `run` and `contribute` require readable JaCoCo XML with one nonempty project
LINE counter and positive measured LINE counts for each selected target. Missing,
malformed, or invalid coverage fails with `baseline_coverage_invalid` or
`final_coverage_invalid`; absent evidence is never reported as 100% coverage.
Target identity must match the full class name, not just a shared source filename.
Contribution mode also requires identical project line totals and class identities/
line totals between baseline and final checks, so a changed measurement scope
cannot masquerade as coverage improvement. Classes may share source lines, so the
class counts are not summed to validate the project counter. The deterministic
Maven eval exercises strict verification, including fresh executed-test evidence.
Symlink/junction paths are rejected before artifact writes and cleanup. The actual
Git commit's tree and blob bytes are validated before push so hooks or clean
filters cannot silently publish a different file than the verified candidate.
The isolated clone uses `core.autocrlf=input` from the initial checkout: a Maven
formatter writing native CRLF on Windows does not make unchanged source files
appear modified. Commit validation permits only CRLF-to-LF normalization of the
verified test bytes. Other whitespace/content changes and arbitrary clean-filter
transformations remain blocked; local manifest SHA-256 still binds exact bytes.

## Real repository validation

The workflow was exercised against `java-diff-utils/java-diff-utils` at
`06438525cfb139ecf813312ff7305b847dd569b9`, selecting module `java-diff-utils`
and class `com.github.difflib.patch.Chunk`, using JDK 17, Maven 3.9.11,
`--generator codex --jacoco`, and constructor-focused generation rules.
Five generated tests passed with no repair; the final module suite executed
152 tests. Class line coverage increased from 31/46 to 38/46; module line
coverage increased from 1428/1588 to 1435/1588. The product's `publish`
command created the test-only draft PR:
https://github.com/java-diff-utils/java-diff-utils/pull/235

This is one verified repository/module combination, not a claim of compatibility
with every Maven project or acceptance by the upstream maintainers. The source
includes Windows log decoding and formatter line-ending regressions found
while exercising this flow.
