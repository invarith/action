# invarith/action

invarith's CI step. It verifies the claims in a repository's `INVARITH.md` against the code, with invarith's hosted service, and invarith's GitHub App reports the results as a check run on the pull request or commit.

This repository holds only a small bootstrapper. invarith's tools, the CLI, the verifier and the runtimes, are private: the action downloads them from invarith with the job's OIDC token, and only repositories with invarith's GitHub App installed get them.

## Setup

Add a workflow, such as `.github/workflows/invarith.yml`:

```yaml
name: invarith

on:
  pull_request:
  push:
    branches: [main]

jobs:
  invarith:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - uses: astral-sh/setup-uv@v10.4.2
      - run: uv sync --locked
      - uses: invarith/action@v0.14.0
        with:
          python: .venv/bin/python
```

A project installed with pip, after `actions/setup-python`, can leave `python` at its default.

A TypeScript or JavaScript project, one with a `package.json` in the project's directory, sets up Node.js and installs its packages with `npm ci` instead, with an action release from v0.8.0 on, the first that holds invarith's TypeScript runtime:

```yaml
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - uses: actions/setup-node@v7
        with:
          node-version: 24
          # The newest 24, not an older one a runner has cached: v0.14.0 needs 24.11 or later.
          check-latest: true
          cache: npm
      - run: npm ci
      - uses: invarith/action@v0.14.0
```

A Java project, one with a Gradle or Maven build file in the project's directory, sets up its JDK and builds the project before the invarith step, in the same job, with an action release from v0.9.0 on, the first that holds invarith's Java tools:

```yaml
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - uses: actions/setup-java@v6
        with:
          distribution: temurin
          java-version: 21
          cache: gradle
      - run: ./gradlew build
      - uses: invarith/action@v0.14.0
```

A Maven project builds with `./mvnw --batch-mode verify`, or `mvn`, with `cache: maven`.

A Kotlin project on the JVM, built with Gradle or Maven, is set up the same way, but with `invarith/action@v0.12.0` or later, the first release whose invarith binds and checks a Kotlin project end to end. invarith reads its Kotlin with the Java tools, and checks its claims in Java harnesses (invarith/backend's decision D106). Its Gradle or Maven build file makes it a Java project to the action, so the `java` input names its JDK, and `skip-languages: java` leaves its Java tools out.

A C# project, one with a project file, a solution or a `global.json` in the project's directory, sets up .NET and restores and builds the project before the invarith step, in the same job, with an action release from v0.12.0 on, the first that holds invarith's C# tools:

```yaml
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - uses: actions/setup-dotnet@v6
        with:
          dotnet-version: 10.0.x
      - run: dotnet build
      - uses: invarith/action@v0.14.0
```

A Go project, one with a `go.mod` or a `go.work` in the project's directory, sets up Go before the invarith step, in the same job, with an action release from v0.12.0 on, the first that holds invarith's Go tools. It needn't build the project first: the step downloads and builds the modules that hold it.

```yaml
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - uses: actions/setup-go@v7
        with:
          # The release go.mod's toolchain line names, or else its go line, if it's
          # 1.26 or later; else set go-version: 1.26 or later instead.
          go-version-file: go.mod
      - uses: invarith/action@v0.14.0
```

- **When it runs:** on pull requests, and on pushes to the default branch. A push's run is what moves invarith's record of the claims forward once a change merges.
- **After the project's dependencies are installed.** The harnesses import the project's code with its dependencies, on the interpreter the `python` input names, or, for a TypeScript project, on the Node.js the `node` input names, from the project's `node_modules`, or, for a Java project, on the JDK the `java` input names, with the classpath the project's build gives, or, for a C# project, on the `dotnet` the `dotnet` input names, with the assemblies the project's build builds, or, for a Go project, built by the `go` the `go` input names, with the modules the step downloads. Install them, or build the project, the way the project's own CI does.
- **A TypeScript project** needs the Node.js that the TypeScript runtime's pinned packages need: for v0.8.0 to v0.14.0, 24.11 or later, or 22.18 or later in the 22 line, as its @babel/parser requires. From v0.10.0, on another release, such as 22.17 or 23, each claim bound in TypeScript is unknown, and its reason names the releases the harnesses need; the project's other claims are checked as before. It needs npm too, which the action installs invarith's TypeScript runtime with, from the npm registry, reading none of the job's npm configuration, such as a registry `actions/setup-node` names for the project's own packages. It needs no Python: if `python` is left at its default, and the runner has no `python`, or one the Python runtime can't be installed for, the action checks the project without its Python runtime, and says so. A project whose `package.json` isn't for the code its contract covers, such as a Python project's formatting tools, can leave the TypeScript runtime out with `skip-languages: typescript`.
- **A Java project** needs a JDK: the `java` the `java` input names, by default the one `actions/setup-java` puts first on the PATH, with a `javac` beside it, which compiles the harnesses. A `java` that's a link, such as `/usr/bin/java`, is followed to the JDK's own. It should be the JDK the project builds with, since the harnesses run the classes its build compiled. With the `java` input left at its default and no JDK found, the action checks the project without its Java tools, and a warning says so; the project then needs a Python interpreter, as a Python project does, unless `python` is left at its default and the step installs another language's runtime for it, such as TypeScript's for a `package.json` beside its build files. With none of them, the step stops, saying what it didn't find. A `java` input the workflow sets, even to `java`, must be a JDK's. GitHub's hosted Ubuntu runners have a JDK on the PATH, so there, a project with a Gradle or Maven build file has its build run by the step even if its workflow doesn't build it, such as a Python project with a `pom.xml` for another part of the repository. Such a project sets `skip-languages: java`, and the action leaves the Java tools out, with a notice. Once the runtimes are installed, the action asks the project's own Gradle or Maven build for its classpath, where it is, with `invarith setup --in-place` (invarith/backend's decision D86). That runs the build again, with the caches the workflow's build used, so it's mostly up to date if the workflow built the project in the same job. It runs on the job's PATH, without the job's means of asking for OIDC tokens. A build that can't give the classpath doesn't stop the step, since a project's build files needn't mean its claims are bound in Java: the check runs without it, each claim bound in Java is unknown, and a warning says so. The build gets at most the `minutes` input's time; one still running then is stopped, and the check runs without the classpath, as for a build that can't give it. A Java project needs no Python either, as a TypeScript project doesn't.
- **A C# project** needs .NET: the `dotnet` the `dotnet` input names, by default the one `actions/setup-dotnet` puts first on the PATH, with an SDK of a .NET release invarith's C# runtime supports, 10 or 11, which compiles the harnesses, as the project's `global.json` settles it, if it has one. With the `dotnet` input left at its default and no `dotnet` found, the action checks the project without its C# tools, and a warning says so; the project then needs a Python interpreter, as a Python project does, unless `python` is left at its default and the step installs another language's runtime for it, such as TypeScript's for a `package.json` beside its build files. With none of them, the step stops, saying what it didn't find. A `dotnet` input the workflow sets, even to `dotnet`, must be found. GitHub's hosted Ubuntu runners have .NET on the PATH, so there, a project with a project file, a solution or a `global.json` has its build run by the step even if its workflow doesn't build it. Such a project sets `skip-languages: csharp`, and the action leaves the C# tools out, with a notice. Once the runtimes are installed, the action builds the project where the workflow built it, with `invarith setup --in-place`, which restores nothing and records what the build built (invarith/backend's decision D122). A project the workflow didn't restore and build fails that build, which doesn't stop the step: the check runs without it, each claim bound in C# is unknown, and a warning says so. The build runs on the job's PATH, with the `dotnet`'s directory first, without the job's means of asking for OIDC tokens, and gets at most the `minutes` input's time, as a Java project's does. A C# project needs no Python either.
- **A Go project** needs Go 1.26 or later: the `go` the `go` input names, by default the one `actions/setup-go` puts first on the PATH, which builds the harnesses with the project's modules. It's installed outside Go's module cache, as `actions/setup-go` installs it, since the harnesses overlay its standard library, which Go won't do for a toolchain in the module cache. Its `go` and the harnesses' build run with `GOTOOLCHAIN=local`, so neither switches to a toolchain the project's `go` or `toolchain` line names: `go-version-file: go.mod` sets up the release go.mod's `toolchain` line names, or else its `go` line. The step's build refuses a `go` older than Go 1.26, the oldest the Go tools build with, or than the project's `go` line, so a project whose go.mod names an older release than 1.26 sets `go-version: 1.26` or later instead (invarith/backend's decision D107). With the `go` input left at its default and no `go` found, the action checks the project without its Go tools, and a warning says so; the project then needs a Python interpreter, as a Python project does, unless `python` is left at its default and the step installs another language's runtime for it, such as TypeScript's for a `package.json` beside its build files. With none of them, the step stops, saying what it didn't find. A `go` input the workflow sets, even to `go`, must be found. GitHub's hosted Ubuntu runners have Go on the PATH, so there, a project with a `go.mod` or a `go.work` for another part of the repository has its modules built by the step; such a project sets `skip-languages: go`, and the action leaves the Go tools out, with a notice. Once the runtimes are installed, the action downloads and builds the modules that hold the project, where it is, with `invarith setup --in-place`, and records them, for the check. On a cold cache, the step's in-place build compiles the standard library with invarith's overlays, so the check's harness builds needn't; Go's module and build caches, which `actions/setup-go` keeps between runs by default, keyed on `go.mod` from its v6, or on `go.sum` with `cache-dependency-path: go.sum`, spare later runs both that and the downloads. A build that fails doesn't stop the step: the check runs without its record, each claim bound in Go is unknown, and a warning says so. The build runs on the job's PATH, with the `go` first, through a directory holding only a link to it, so nothing else beside the `go` comes first too, without the job's means of asking for OIDC tokens, and gets at most the `minutes` input's time; the check builds the harnesses with the same `go`, first on its PATH the same way. A Go project needs no Python either.
- **`fetch-depth: 2`.** On a pull request, the checkout is GitHub's merge commit, and invarith compares it with its first parent, the base.
- **Permissions:** `id-token: write`, so the job can sign in to invarith with its OIDC token, and otherwise only `contents: read`. No secret is needed.
- **`id-token: write` is the job's, not the step's.** While a job has it, every step of the job, and anything a step runs, such as a dependency's build or install script, can ask GitHub for an OIDC token with any audience, and the action can't take the job's means of asking for OIDC tokens from the job's other steps. So give `id-token: write` to the job that runs the action, as the example does, not in the workflow's top-level `permissions`, which give it to every job, and run nothing else in that job that needs it, such as a deploy. A service that trusts this repository's GitHub tokens, such as a cloud account or a check of a keyless signature, names what it trusts them from more narrowly than the repository and the branch, so that it refuses a token this job's steps ask for: a workflow file other than the one that runs the action, by the token's `workflow_ref` claim; a reusable workflow this job doesn't call, by `job_workflow_ref`; or a GitHub environment this job doesn't use, by `environment`. One that checks only the token's `sub` claim, as an AWS role does, finds an environment there by default, and `job_workflow_ref` only once the repository's subject claim template includes it. The token the action asks for has invarith's audience, `https://invarith.ai`, which a service that checks its tokens' audience refuses.
- **Pin the action** to a full release tag, such as `invarith/action@v0.14.0`, or to a release's commit SHA. A release's tag is the version of the invarith release it runs. A commit between releases runs the release merged before it, with a bootstrapper no release named; one before the first release names none, and fails saying so.
- **Never run it under `pull_request_target`,** which would run a fork's code with this repository's permissions. The action refuses to.
- **Linux runners only,** on x86_64 or arm64, GitHub-hosted or self-hosted. The runner needs `bash`, which runs the step, `curl`, `tar`, `gzip` and `sha256sum`, which fetch, unpack and check uv, and `git`, which the check reads the checkout with.

## Inputs

| Input | Default | What it is |
|---|---|---|
| `python` | `python` | The project's Python interpreter, with the project's dependencies installed: a name on the PATH, or a path, such as `.venv/bin/python` |
| `node` | `node` | For a TypeScript or JavaScript project, one with a `package.json`, the project's Node.js: a name on the PATH, or a path. It must be found, with an npm beside it or on the PATH, or the step stops |
| `java` | the `java` on the PATH | For a Java project, one with a Gradle or Maven build file, the project's JDK's `java`, with a `javac` beside it: a name on the PATH, or a path. If the workflow sets it, even to `java`, it must be a JDK's |
| `dotnet` | the `dotnet` on the PATH | For a C# project, one with a project file, a solution or a `global.json`, the project's `dotnet`: a name on the PATH, or a path. If the workflow sets it, even to `dotnet`, it must be found |
| `go` | the `go` on the PATH | For a Go project, one with a `go.mod` or a `go.work`, the project's `go`: a name on the PATH, or a path. If the workflow sets it, even to `go`, it must be found |
| `skip-languages` | none | The languages whose runtimes the action leaves out, though the project has their files, such as a Gradle build for another part of the repository: `java`, `typescript`, `csharp` or `go`, in any case, separated by spaces or commas. A Kotlin project's is `java`. A claim bound in a language left out isn't checked. Another name stops the step; a language the project has no files of is ignored |
| `project` | `.` | The project's directory, in the repository: its files decide which languages' runtimes the action installs, a Java, C# or Go project's in-place build runs there, and the check runs the project's code from there. The contract is the repository root's `INVARITH.md`, and a contract elsewhere isn't checked. Up to v0.12.0, with none at the root, there's nothing to check, and the step exits without one. From v0.13.0, the step stops where the project's directory, or one between it and the root, holds one and the root doesn't (invarith/backend's decision D176) |
| `minutes` | `15` | The check's time, in minutes: a finite number above 0, such as `7.5`. Each in-place build of a Java, C# or Go project, before the check, gets as long again, so the step can take longer |
| `server` | `https://api.invarith.ai`, invarith's; up to v0.12.0, `https://api-vrykmtpcja-uc.a.run.app`, which still answers | The invarith server's address: an `https` address, or `http` on this machine, `localhost`, `127.0.0.1` or `::1`. Slashes at its end are dropped |

An input set to nothing, as `${{ vars.NAME }}` is where the variable isn't set, takes its default, but for `server` and `minutes`, which stop the step.

## Pull requests from forks

GitHub gives a fork's workflows no OIDC token, so invarith doesn't verify a pull request from a fork, or one whose head repository GitHub no longer has, such as a deleted fork's. The action exits without verifying, and invarith's App posts a neutral check run saying so. The default-branch run checks the code once it merges. To verify it before then, a maintainer can push the branch to the repository and open a pull request from there.

## What it does

1. **`bootstrap.sh`** downloads uv, at the version it pins, from uv's GitHub releases, and checks it against the SHA-256 it lists. uv then installs a Python 3.15 of its own, under `$RUNNER_TEMP/invarith`, and `bootstrap.py` runs on it, isolated from the job's Python settings, never on a Python uv finds in the checkout, such as the project's `.venv`, or on the PATH. Where it can't go on, such as outside a GitHub Actions job, on a runner other than Linux on x86_64 or arm64, or where uv's download doesn't match its SHA-256, it stops with 2, saying why.
2. **`bootstrap.py`:**
   1. refuses to run under `pull_request_target`, and exits, with a notice, on a pull request from a fork, or one whose head repository GitHub no longer has;
   2. reads the invarith release this action release names, from `release/`;
   3. finds the runtimes the project needs, as the inputs name them: its interpreter; for a TypeScript project, one with a `package.json`, its Node.js; for a Java project, one with a Gradle or Maven build file, its JDK; for a C# project, one with a project file, a solution or a `global.json`, its `dotnet`; and for a Go project, one with a `go.mod` or a `go.work`, its `go`. Which files make a project need which runtime, the release's `invarith.json` lists, unless the `skip-languages` input leaves the language out. A JDK, `dotnet` or `go` left at its input's default and not found leaves that language's tools out, with a warning. A project that needs another language's runtime the step installs needs no interpreter where the `python` input is left at its default and either none is found or the Python runtime can't be installed for it;
   4. asks the job's OIDC token service for a token for invarith's audience, and invarith's server for short-lived links to that release's packages (`GET /v1/releases/{version}`), of which it keeps those of the packages the project needs;
   5. downloads each package, and checks it against the SHA-256 in `release/`, which the server must list for it too;
   6. installs them under `$RUNNER_TEMP/invarith`, never into the project's environment, and has a Java, C# or Go project's own build run where the project is, with the job's caches, each without the job's means of asking for OIDC tokens:
      - the CLI and the verifier in a virtual environment of their own, on uv's Python 3.15;
      - the Python harness runtime and its pinned packages in a directory of their own, for the project's interpreter;
      - for a TypeScript project, the TypeScript harness runtime in a directory of its own: its pinned packages, installed by the npm beside the project's Node.js, or else the job's, with `npm ci --ignore-scripts`, and the runtime's own package unpacked beside them;
      - for a Java project, the Java tools' jars in a directory of their own, never on the project's build path, and then the classpath the project's own build gives, where it is;
      - for a C# project, the C# tools' archive, unpacked in a directory of its own, never in the project's build, and then what the project's own build builds, where it is;
      - for a Go project, the Go tools' archive, the Go runtime's source, unpacked in a directory of its own, never in the project's module, and then the modules that hold the project, downloaded and built where it is;
   7. runs `invarith check`, the one command it gives the job's means of asking for OIDC tokens, which the check signs in with. That keeps them from what reads its own environment only: a process the runner's user runs could still read them from the step's own processes, through `/proc`. The check's exit code is the step's: 0 for success or neutral, or with no contract to check, 1 for failure, including a run that stopped, such as for a pull request that changes `INVARITH.md` and other files together, and 2 when the run can't be checked. Before the check, `bootstrap.py` exits with 0 on a pull request it doesn't verify (step 1), and with 2, saying why, wherever it stops.

Nothing invarith's tools need is resolved from a package index. The third-party packages the tools need are pinned in `release/`, each with its hashes, and installed with `--require-hashes`, or, for the TypeScript runtime, each with its integrity, in an npm lockfile, which `npm ci` installs as written, running none of their install scripts; invarith's own packages are installed only once their SHA-256s check out. The Java runtime's jar holds its one third-party dependency shaded into it, at the version invarith's build pins: ASM, from v0.11.0 on, and Byte Buddy before (invarith/backend's decision D102). The C# tools' archive carries the third-party assemblies they need, such as Lib.Harmony's, at the versions invarith's lock files pin.

Each job calls invarith's server, at the `server` input's address: by default `api.invarith.ai`, or up to v0.12.0 `api-vrykmtpcja-uc.a.run.app`. It downloads uv, a Python and those packages, tens of megabytes: uv from GitHub; the Python from Astral's `releases.astral.sh`, or else GitHub; invarith's packages from the links invarith's server gives; the pinned third-party packages from the Python Package Index; and, for a TypeScript project, those of the TypeScript runtime from the npm registry. For a Java project, the project's build downloads whatever the workflow's caches don't hold, such as Gradle or Maven and the project's dependencies, from where the build gets them. For a Go project, the step's build downloads the modules that hold the project that Go's module cache doesn't, from the module proxy the job's Go settings name, unless the project vendors them.

## Releases

Each release of this action runs one invarith release, and has its version: `invarith/action@vX.Y.Z` runs invarith X.Y.Z. A change to the action alone ships with the next invarith release (invarith/backend's decision D56). A release's files are in `release/`:

- **`invarith.json`:** the invarith release's version, and each of its packages with its SHA-256: its wheels, under `packages`; in a release that holds the TypeScript runtime, its npm package, under `typescript_runtime`; in one that holds the Java tools, the Java runtime's jar and the Maven extension's, under `java_runtime`; in one that holds the C# tools, from v0.12.0 on, their archive, under `csharp_tools`; and in one that holds the Go tools, from v0.12.0 on, theirs, under `go_tools`. Under `markers`, from v0.9.0 on, the files whose presence in a project's directory makes the action install each of those runtimes for it, as invarith's adapters name them, each a file's name, or a pattern of one, such as C#'s `*.csproj` (invarith/backend's decision D87). An earlier release, without them, makes a TypeScript project one with a `package.json`;
- **`cli.txt`:** the third-party packages the CLI and the verifier need, pinned with their hashes, as the invarith release's lockfile has them;
- **`runtime.txt`:** the third-party packages the Python harness runtime needs, such as Hypothesis, pinned the same way;
- **`typescript-runtime-lock.json`,** in a release that holds the TypeScript runtime: the third-party npm packages the TypeScript runtime needs, such as tsx and fast-check, as an npm lockfile, each pinned to a version, with the npm registry's URL for it and its integrity (invarith/backend's decision D82);
- **`changelog.md`,** in each release after invarith 0.13.0: the release's section of invarith's customer changelog, what it changes for a customer, which the release's notes start with. A release after 0.13.0 without it, or with a link or an image whose target isn't an absolute URL, which would resolve against the release's page, is refused.

`cli.txt` and `runtime.txt` are in the requirements format `uv export` writes.

invarith's release workflow writes the files and attaches them to invarith's own release. To make the matching release here:

1. On a branch from `main`, download them into `release/`:

   ```bash
   gh release download vX.Y.Z --repo invarith/backend --dir release --clobber --pattern invarith.json --pattern cli.txt --pattern runtime.txt --pattern typescript-runtime-lock.json --pattern changelog.md
   ```

2. Open a pull request, "Release invarith X.Y.Z", and merge it once CI passes. CI checks the files (`tests/test_release.py`).
3. Once CI passes on that push to `main`, the release workflow (`.github/workflows/release.yml`) runs, from `main`'s newest commit, so its script, `release_notes.py`, is the workflow's.
   - **The release's commit:** it finds the commit that last changed `release/invarith.json` at or before the commit CI checked, with `release_notes.py commit`. That fails for a commit that isn't on `main`'s history, since a push of a tag named `main` starts the workflow too, and in a shallow history, where it can't tell.
   - **Its version:** it reads the version that commit's `release/` names, extracted with `git archive`, with `release_notes.py unreleased --release`, which fails on a version that isn't `X.Y.Z`, and prints nothing for one that has a GitHub release already. Where the releases can't be listed, the run fails.
   - **The tag:** unless that version is released, it checks that a CI run of a push passed on the release's commit, and tags that commit, not a later push's, which would hold changes the release doesn't name. It pushes the tag with [the release tags' key](#the-release-tags-key), in a job of its own, the only one that can read the key.
   - **The GitHub release,** made once the tag is there: its notes start with `changelog.md`, where the release holds it, then a rule, then list invarith's packages with their SHA-256s, and the pinned packages (`release_notes.py notes --release`), and it's marked Latest only where its version is the newest one tagged when it's made.

   A push to `main` whose `release/` names a version that's released already tags nothing, so a change to the action alone ships with the next release. Deleting a version's GitHub release while `release/` names it doesn't withdraw it: the next push to `main` makes it again. A release that's wrong is replaced with a new version, and its own notes can be edited to say so.

   The ruleset in `.github/rulesets/action-main.json` (Rules and updates, below) doesn't need a pull request's branch to be up to date with `main`, so the commit a squash merge lands may hold another change merged meanwhile. CI runs on it as on every push to `main`, each push with a run of its own that no later push cancels, and the release waits for it:
   - **While CI is still running on the release's commit,** a later push's release run leaves the release to that commit's own run, with a notice.
   - **Where CI failed on it, or never ran,** as for a commit whose message asks GitHub to skip CI, a later push's release run fails with an error saying so. Re-run CI on that commit where it failed for a reason outside it. Otherwise, once a later commit on `main` passes CI with the same `release/`, run the release workflow by hand, from `main`, in the Actions tab, with `commit` naming that commit; `release_notes.py on-main` checks that it's on `main`'s history and holds `release/invarith.json`, and the workflow checks CI passed on it as before, and tags it.
   - **Runs wait their turn:** the workflow runs one release at a time, and with `queue: max`, a run waits its turn rather than be cancelled by the next.
   - **A run that fails,** as when the tags can't be listed, is re-run in the Actions tab. A re-run keeps the commit CI checked. One that stopped after pushing the tag makes the GitHub release that's missing, since a tag that's at the release's commit already is left as it is. So does the next push to `main`, unless the run was started by hand: that one is re-run, or started again with the same `commit`. Where the version's tag is at another commit and has no GitHub release, each run fails, as git refuses to move the tag: run the workflow by hand, with `commit` naming the commit that's tagged.

## Development

With Python 3.15, uv 0.13.7 or later (`pyproject.toml`) and shellcheck, and for the TypeScript tests that install for real, Node.js and npm:

```bash
uv sync
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
shellcheck bootstrap.sh
```

The tests stand in for GitHub's token service and invarith's server. Some of them install small packages built in the test, for real, which they skip without `uv` on the PATH: wheels with uv; for a TypeScript project, npm packages with the npm beside the `node` on the PATH, which they skip without one too; for a small Java project and a small Kotlin one, the Java tools' jars; and for a small C# project and a small Go module, the C# and the Go tools' archives, unpacked; the Java, C# and Go ones with a stand-in CLI whose setup and check record how they were run, so no project is built. Two of them check that a package pinned with another hash or integrity isn't installed. CI runs them with the uv `bootstrap.sh` pins, which `setup-uv`'s `version` names in each workflow, and on the Node.js release invarith's TypeScript image holds. It sets `INVARITH_TESTS_REQUIRE_TOOLS` to `1`, under which a test that installs for real fails, rather than skips, without `uv`, or for a TypeScript project, `node` and `npm`, and fails where the `uv` on the PATH isn't the one `bootstrap.sh` pins, whatever installed it. `tests/test_workflows.py` checks that each workflow's `setup-uv` names that uv, and that CI sets the variable.

CI also runs `bootstrap.sh` for real on x86_64 and arm64 runners (the `bootstrap` job in `.github/workflows/ci.yml`): it fetches uv, checks it, has it install Python 3.15, and runs `bootstrap.py` on it, as for a pull request from a fork, which exits before asking for a token or installing anything.

### Rules and updates

`.github/rulesets/action-main.json` defines the ruleset "CI must pass on main": a pull request can merge into `main` only once the `All jobs passed` check from GitHub Actions has succeeded, and no one can bypass it. The pull request's branch needn't be up to date with `main`. That job needs every other CI job, so adding or renaming a job doesn't change the ruleset; but a new job counts only once it's added to the `needs:` of `all-jobs-passed` in `.github/workflows/ci.yml`, which nothing checks. The org ruleset "Default branches" covers the rest of the default branch's protection. It's applied once, with:

```bash
gh api -X POST repos/invarith/action/rulesets --input .github/rulesets/action-main.json
```

After that, with the ruleset's ID from `gh api repos/invarith/action/rulesets`:

```bash
gh api -X PUT repos/invarith/action/rulesets/<id> --input .github/rulesets/action-main.json
```

`.github/rulesets/action-tags.json` defines the ruleset "Release tags": no one can update or delete a tag matching `refs/tags/v*`, the release tags workflows pin the action to, and no one can bypass it. A release that's wrong is replaced with a new version, never by moving its tag. It's applied once, with:

```bash
gh api -X POST repos/invarith/action/rulesets --input .github/rulesets/action-tags.json
```

After that, with the ID of "Release tags" from `gh api repos/invarith/action/rulesets`:

```bash
gh api -X PUT repos/invarith/action/rulesets/<id> --input .github/rulesets/action-tags.json
```

`.github/rulesets/action-tag-creation.json` defines the ruleset "Release tag creation": only a deploy key can create a tag matching `refs/tags/v*`, and the repository's one deploy key is [the release tags' key](#the-release-tags-key). It's a ruleset of its own because a bypass covers every rule of its ruleset, so in "Release tags" it would let the key move and delete tags too. It's applied once, with:

```bash
gh api -X POST repos/invarith/action/rulesets --input .github/rulesets/action-tag-creation.json
```

After that, with the ID of "Release tag creation" from `gh api repos/invarith/action/rulesets`:

```bash
gh api -X PUT repos/invarith/action/rulesets/<id> --input .github/rulesets/action-tag-creation.json
```

`.github/rulesets/action-release-branches.json` defines the ruleset "No branch named as a release": no one can create a branch whose name starts with `v` and a digit. A workflow's `uses:` takes a branch's name as it takes a tag's, so a branch named as a version that isn't released yet would run for whoever names that version. It's applied once, with:

```bash
gh api -X POST repos/invarith/action/rulesets --input .github/rulesets/action-release-branches.json
```

After that, with the ID of "No branch named as a release" from `gh api repos/invarith/action/rulesets`:

```bash
gh api -X PUT repos/invarith/action/rulesets/<id> --input .github/rulesets/action-release-branches.json
```

`tests/test_rulesets.py` checks what each ruleset protects.

### The release tags' key

Customers pin the action to a release tag, so only the release workflow can create one, on a commit CI passed. It pushes the tag with a deploy key, whose private half is the secret `RELEASE_TAG_KEY` of the environment `release`. Only a run on `main` can use that environment, so only a workflow that's been merged there reads the key. The workflow's own token, `GITHUB_TOKEN`, wouldn't do: every workflow run in the repository has the same identity, one on a branch included.

- **Keep it the only deploy key with write access,** since the ruleset "Release tag creation" lets every one that has it create a `v*` tag.
- **Setting it up, or replacing it,** takes an admin of the repository, with `gh` signed in, and deploy keys allowed in the organization's settings, under **Member privileges**. The environment comes first, limited to `main`:

  ```bash
  gh api -X PUT repos/invarith/action/environments/release --input - <<'JSON'
  {"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
  JSON
  ```

  ```bash
  gh api -X POST repos/invarith/action/environments/release/deployment-branch-policies -f name=main -f type=branch
  ```

  Then the key, made in a directory of its own. This prints its public half, and nothing prints the private one:

  ```bash
  keys="$(mktemp -d)" && ssh-keygen -q -t ed25519 -N "" -C "invarith/action release tags" -f "$keys/key" && cat "$keys/key.pub"
  ```

  Add the public half in the browser, on the repository's [new deploy key page](https://github.com/invarith/action/settings/keys/new), titled "Release tags", with **Allow write access** ticked. Don't add it with `gh`: GitHub [deletes a deploy key](https://docs.github.com/en/rest/deploy-keys/deploy-keys) once the token that added it is revoked, as `gh`'s is after a year unused, or when its access to your account is removed.

  Then save the private half as the secret, and delete both files:

  ```bash
  gh secret set RELEASE_TAG_KEY --env release --repo invarith/action < "$keys/key" && rm -r "$keys"
  ```

  If a step fails and you stop there, delete the files, with `rm -r "$keys"`, and the deploy key, if it was added, as below.

- **After replacing it,** delete the old one: `gh repo deploy-key list --repo invarith/action` gives each key's ID, and `gh repo deploy-key delete <id> --repo invarith/action` deletes it.
- **Merging to `main` is what lets a workflow read it,** so once more than one person can merge there, a pull request needs an approval from someone else.
- **If a release can't wait for a key that works,** an admin makes it by hand, once CI has passed on the release's commit. They set the ruleset "Release tag creation" to **Disabled**, and, in a clone of `main` at its newest commit, push the tag and make the GitHub release, which the workflow then takes as done:

  ```bash
  commit="$(uv run release_notes.py commit)" && version="$(uv run release_notes.py version)" && git push origin "${commit}:refs/tags/v${version}"
  ```

  ```bash
  notes="$(uv run release_notes.py notes)" && gh release create "v${version}" --verify-tag --title "v${version}" --notes "${notes}"
  ```

  Then they enable the ruleset again.

GitHub's private vulnerability reporting is on, so a security researcher can report a vulnerability privately, as `SECURITY.md` says. It's a repository setting, turned on once, with:

```bash
gh api -X PUT repos/invarith/action/private-vulnerability-reporting
```

`gh api repos/invarith/action/private-vulnerability-reporting` answers whether it's on.

Dependabot updates the actions every workflow uses, CI's and the release workflow's, weekly (`.github/dependabot.yml`). The rest changes by hand: uv's version and checksums in `bootstrap.sh`, and with them its version in each workflow's `setup-uv` and the floor of `pyproject.toml`'s `required-version`, which `tests/test_workflows.py` checks against it; the Python release, the `3.15` of `bootstrap.sh`'s `uv python install` and `uv python find` and their messages, `CLI_PYTHON` in `bootstrap.py`, `--python 3.15` in `.github/workflows/release.yml`, and `requires-python` in `pyproject.toml`; the development tools `uv.lock` pins; and the Node.js release CI sets up, `node-version` in `.github/workflows/ci.yml`, which follows the one invarith/backend's `adapters/typescript/image/Dockerfile` holds.

## Reporting a vulnerability

Please report a security vulnerability in invarith privately, not in a public issue, pull request or discussion: [`SECURITY.md`](SECURITY.md) says how, and what to expect.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
