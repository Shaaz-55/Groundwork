# Groundwork

Groundwork reviews GitHub pull requests and posts one advisory summary, updated on subsequent runs. Each finding includes a specific behavior, an exact changed line and a link for the maintainer. A maintainer decides whether to merge.

## Run the demo

From this directory, using Python 3.10 or newer, run

```sh
python3 -m groundwork demo
python3 -m groundwork evaluate
python3 -m unittest discover -s tests -v
```

The demo changes the expired-session branch to return `"valid"`. It displays the patch, scripted model responses, gate decisions and the actual result of checking the test assertion. The offline fixtures require no packages, network connection or credentials. To run the same inputs through OpenAI, set `OPENAI_API_KEY` in your environment and add `--live-model` to either demo command. The outage case always injects a failure.

## Enable GitHub reviews

1. Put the `groundwork/` directory and `.github/workflows/groundwork.yml` at the root of the target GitHub repository on its default branch.
2. In **Settings → Secrets and variables → Actions**, add a repository secret named `OPENAI_API_KEY` for an API project with billing and model access. The default is `gpt-4.1-mini`. To change it, set the Actions variable `GROUNDWORK_MODEL` to a model that supports structured output through the Responses API.
3. Enable Actions and allow the workflow's `contents: read` and `pull-requests: write` permissions. Open, update or reopen a PR. Inspect **Actions → Groundwork PR review** and the summary on the PR conversation.

The hosted model receives the patch, selected repository text and check results. Input may include private code. The workflow runs trusted reviewer code on a GitHub-hosted runner. PR source is read as data from immutable Git objects. The model has no token, shell or GitHub tools. The Python process uses the built-in GitHub Actions token to read the PR and create or update its comment.

## Review workflow

- Retrieve the changed-file list and unified patches. Parse each hunk and index additions and deletions with their respective line numbers.
- Fetch changed source from the PR head. Search the tree for matching module and test names and Python imports. Read up to eight related files.
- Compile Python in memory, parse JSON and check supported test examples. The example interpreter recognizes a top-level `test_*` function containing one equality assertion against an imported pure function. It evaluates literal positional arguments, conditions, equality and return values without importing or executing PR modules. Other test frameworks, fixture setup, packages and full integration suites remain outside these checks. Other text languages still receive model review.
- Ask the model for candidate defects. Require an exact file, side, line and verbatim quote from the patch. Send anchored candidates through a second model pass with the code and check results. This step can still misjudge behavior.
- Recheck PR state before publishing. If a tool fails or a patch is unavailable, report an incomplete review and fail the Actions step. If GitHub prevents commenting, the failure is visible in Actions. Results identify the reviewed head SHA.

The current bounds are 50 changed files, 75,000 patch characters, 100 KB per selected blob and 110,000 source characters in total. Missing textual patches, unsupported file objects, invalid UTF-8 and truncated trees produce incomplete reviews. A pure rename can be reviewed without textual additions or deletions.

## Evaluation

| Fixture | Expected outcome |
| --- | --- |
| Normal comment edit | No finding |
| Seeded expired-session regression | Finding on the changed return in session.py at line 3 |
| Return value changed with no demonstrated consumer contract | Withhold the speculative finding |
| Model outage | Incomplete review |

The evaluation prints finding precision, known-defect coverage, non-issue flag rate and elapsed agent time. The offline responses exercise the pipeline deterministically. For live runs, the automatic score matches the seeded location and behavior keywords. A human should confirm that the explanation identifies the actual defect before treating that score as model precision.

To measure review effort, time a reviewer from opening a patch to correctly explaining the behavior and locating the changed line. Compare unaided review with review using the Groundwork comment on comparable unfamiliar cases, alternating the order between reviewers. Record correctness alongside seconds. Human verification time has not been measured.
