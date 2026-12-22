# feedstock-ci-fingerprint

Prototype: check that the CI files of a conda-forge feedstock were
written by a trusted re-render service, before a package is published.

## The problem

Every feedstock contains generated CI files (workflow files, build
scripts, the list of builds). Nobody reviews them, so a hand edit can go
unnoticed, and the package it builds is published anyway.

## The idea

Only one trusted service re-renders feedstocks. After each re-render it
writes a signed fingerprint of the CI files into the feedstock. The
upload server refuses packages from commits whose CI files do not match
a valid fingerprint.

```mermaid
sequenceDiagram
    participant M as Maintainer
    participant S as Re-render service
    participant F as Feedstock repo
    participant C as CI job
    participant U as Upload server

    M->>F: change recipe (pull request)
    M->>S: please re-render
    S->>S: run conda-smithy
    S->>S: checksum CI files, sign the list
    S->>F: commit CI files + fingerprint
    M->>F: merge (squash is fine)
    F->>C: build starts
    C->>U: upload request + identity token
    U->>U: verify token, take commit X from it
    U->>F: read CI files + fingerprint at commit X
    U->>U: verify
    alt fingerprint valid
        U->>U: publish package
    else not valid
        U->>M: refuse, open an issue
    end
```

## The fingerprint

Two files in the root of the feedstock:

- `.ci-fingerprint.json`: what the service vouches for.
- `.ci-fingerprint.sig`: the service's signature of exactly that file.

```json
{
  "feedstock": "numpy-feedstock",
  "smithy_version": "3.50.0",
  "files": {
    ".ci_support/linux_64_python3.12.yaml": "9f2c...",
    ".github/workflows/conda-build.yml": "41ab...",
    ".scripts/build_steps.sh": "c07d..."
  }
}
```

The CI files are everything under `.github/workflows`,
`.azure-pipelines`, `.scripts`, `.ci_support`, and `azure-pipelines.yml`.

The fingerprint is ordinary file content, not a commit signature. That
is why it survives squash and rebase merges, which create new commits.

## Which commit? The identity token

The fingerprint says "the CI files of commit X are good". It does not
say which commit a job was built from. If the job could tell the server
that itself, a tampered job would simply name an older, clean commit.

So the commit must come from someone the job cannot influence. GitHub
gives each job a short-lived, signed identity token that names the
repository, the branch and the commit the job runs for. The job passes
it on with the upload request, and the server reads the commit from it.

| Statement | Who says it | Can the job fake it? |
|---|---|---|
| "The CI files of commit X are good" | the re-render service (fingerprint) | no |
| "This job runs commit X" | GitHub (identity token) | no |

Both are needed. `server.py` does both checks.

## What the server checks

```mermaid
flowchart TD
    A[Upload request with identity token] --> T{Token signed by GitHub,<br>for this feedstock,<br>a push to a branch?}
    T -- no --> R[Refuse]
    T -- yes --> X[Take commit X from the token,<br>read its files]
    X --> B{Signature of the<br>fingerprint valid?}
    B -- no --> R
    B -- yes --> C{Fingerprint is for<br>this feedstock?}
    C -- no --> R
    C -- yes --> D{conda-smithy version<br>new enough?}
    D -- no --> R
    D -- yes --> E{Every CI file matches<br>its checksum, none added<br>or removed?}
    E -- no --> R
    E -- yes --> P[Publish]
```

Each check stops one attack:

| Check | What it stops |
|---|---|
| Identity token | a job naming a commit it was not built from; uploads from pull requests and from other repositories |
| Signature | an edited fingerprint, or one made by someone else |
| Feedstock name | copying signed CI files from another feedstock |
| Minimum conda-smithy version | going back to old CI files with a known weakness |
| Checksums and file list | a changed, added or removed CI file |

## Caveats

**What it does not protect against**

- **Changes to the inputs.** The service signs whatever conda-smithy
  produces from the recipe and `conda-forge.yml`. Someone who may change
  those can still change what CI does, for example the build image or
  the package that provides the upload client. The same goes for a
  feedstock's own `templates/` folder and `skip_render` entries, unless
  the service ignores them.
- **Going back to an older signed state.** A fingerprint never expires.
  Old CI files of the same feedstock stay acceptable as long as their
  conda-smithy version is above the minimum.
- **Azure.** The identity token check here is for GitHub Actions only.
  Azure Pipelines has such a token too, with other fields; see the
  tests in `token-test`.
- **The package itself.** Nothing here shows that the uploaded file is
  the output of that build.

**The signing key**

- **One key for all feedstocks.** Whoever gets it can approve any CI
  file in any feedstock.
- **The service renders untrusted recipes.** Rendering and signing have
  to be strictly separated, so that nothing in a recipe can reach the
  key.
- **Changing the key** makes all existing fingerprints invalid, unless
  the server accepts the old and the new key for a while.
- A possible way out is keyless signing (sigstore), where the service
  proves its identity per run and holds no long-lived key. Not tried.

**What changes for people and bots**

- **No local re-render any more.** A re-render done on a laptop has no
  valid fingerprint.
- **Every re-render goes through the service**: maintainers, the
  autotick bot with its many pull requests, migrations, and the job
  that creates new feedstocks.
- **If the service is down**, no CI file can change, anywhere.
- **Merge conflicts.** Two pull requests that both re-rendered conflict
  in the fingerprint. After one is merged, the other has to be
  re-rendered again. A merge that mixes CI files from two branches gives
  a state nobody signed, and is refused.
- **Rollout.** Every feedstock needs one re-render by the service
  before the server can start refusing uploads.

**Limits of this prototype**

- Only file contents are covered, not file permissions or symbolic
  links.
- The squash merge test is a local simulation, not GitHub's merge
  button.

## What the prototype is, and is not

| Real system | In this prototype |
|---|---|
| Re-render service | `fingerprint.py sign`. It does not re-render; it fingerprints the CI files that are there |
| Upload server | `server.py`. It verifies the identity token, reads the files of that commit from git, and verifies the fingerprint |
| Service key | `demo-service.key` and `demo-service.pub`, a throwaway pair made with `fingerprint.py keygen` |
| A feedstock with a CI job | this repository itself, see below |

### The demo in CI

This repository plays the feedstock. Its only CI file is
`.github/workflows/demo.yml`, and `.ci-fingerprint.json` is the signed
fingerprint of it. On every push the workflow asks GitHub for an
identity token and pipes it into `server.py`, which prints `OK` or
`REFUSED`.

Changing the workflow file without signing again makes the job fail,
which is the point. To sign again:

```
pixi run python fingerprint.py sign . --smithy-version 3.50.0 --key demo-service.key
```

Two demo shortcuts:

- The private key `demo-service.key` is committed on purpose, so anyone
  can sign. It protects nothing. In a real system it would exist only
  inside the re-render service.
- The "server" runs inside the same CI job it is checking, and takes
  the public key from the repository. A real server is a separate
  machine with its own copy of the public key.

## Usage

```
pixi run test

pixi run python fingerprint.py keygen test.key test.pub
pixi run python fingerprint.py sign   path/to/x-feedstock --smithy-version 3.50.0 --key test.key
pixi run python fingerprint.py verify path/to/x-feedstock --min-smithy-version 3.40.0 --key test.pub
```

`verify` prints `OK`, or the reasons followed by `REFUSED`.

## Tests

`test_fingerprint.py` builds a small fake feedstock and checks:

- accepted: untouched feedstock, a recipe change, the same content after
  a squash merge;
- refused: changed script, changed list of builds, added workflow file,
  removed file, edited fingerprint, wrong key, missing fingerprint,
  fingerprint used for another feedstock, too old conda-smithy version;
- upload requests: accepted from a clean commit; refused from a tampered
  commit, from a pull request, when not started by a push, and with a
  token of another repository.

The tests use made-up token contents. The real token, with GitHub's
signature, is only checked in the CI demo.
