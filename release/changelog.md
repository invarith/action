### What's new

- **Go: a claim on code that reads the clock can be checked at a fixed time.** A binding can stub `time.Now`, which `time.Since` and `time.Until` read too, so the claim's result doesn't depend on the day the check runs. The time it was checked at is an assumption of the result. A clock your code reads as its packages initialize, in a package-level variable's value or an `init` function, isn't stubbed. invarith's server starts making these bindings in an update after this release.
- **`invarith try` builds on the working copy's earlier trials.** Each trial drafts the contract again. A claim whose text comes out the same normally keeps its formal claim and examples, and only the others are compiled, where any difference compiled the whole contract again. For this, the CLI keeps a random identifier in `.invarith/project-id`, which git ignores, and sends it to invarith's server with each trial. `invarith init` still takes a compilation of the whole contract, the one your repository's first CI run checks. It's also what uses your edits to the draft in `.invarith/INVARITH.md`, which another `invarith try` replaces.

### What changed in results

- **Code that reaches for the network, whatever it does next, leaves the claim unknown,** "harness error (network)", in every language. Harnesses run with the network blocked, so code that catches the refusal and goes on, as with a default, takes a path the claim isn't about. Before, that could be a counterexample or a pass: in Python and Go unless the error the code ended with carried the refusal, and in C#, Java and TypeScript where the code returned. The check names the place in your code that reached for the network, where it can tell. This includes a call the claim doesn't need, such as an analytics client's, until the claim's binding stubs it.
- **Code that couldn't load something it needs leaves the claim unknown,** "harness error (load)", where it was a counterexample:
  - **Python and TypeScript:** a package or a module imported inside a function that isn't installed, and in TypeScript a native addon that doesn't load;
  - **Java and Kotlin:** a class, a method or a field the runtime classpath lacks, such as one from a dependency the build has only at compile time, and a native library that doesn't load;
  - **C#:** a type or a member that the loaded version of an assembly lacks, and a native library that doesn't load. An assembly that couldn't be loaded was already one.
- **Your repository's bindings are made again** on each branch's next push, since they name the version of invarith's adapters they were made for. Its compiled claims aren't.

### What to do

- **Move your workflows to `invarith/action@v0.14.0`,** or merge Dependabot's pull request for it. Where your Go code reads the clock, do it soon: in an update after this release, invarith's server starts making bindings that stub Go's clock. Earlier releases of the action and the CLI refuse them, which leaves their claims unknown, "harness error".
- **Upgrade the CLI by running the install command again:** `curl -LsSf https://api.invarith.ai/install.sh | sh`. The CLI never updates itself. `invarith --version` prints the version installed.
- **Where a claim is unknown with "harness error (load)" in Python or TypeScript,** install the package the check names in the job, before the invarith step. The step runs your code with what the job installed.
