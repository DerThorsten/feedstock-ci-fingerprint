"""What the upload server would do with an upload request.

The request carries an identity token from the CI provider. The server
takes the built commit from that token, never from the job's own claim,
and checks the fingerprint of the CI files at exactly that commit.
"""

import argparse
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import jwt

from fingerprint import verify

ISSUER = "https://token.actions.githubusercontent.com"
AUDIENCE = "feedstock-ci-fingerprint-demo"


def verify_token(token: str) -> dict:
    """Check that GitHub signed the token for us, and return what it says."""
    key = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks").get_signing_key_from_jwt(token)
    return jwt.decode(
        token, key.key, algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER
    )


def check_upload(
    claims: dict, repository: str, repo_dir: Path, min_version: str, public: Path
) -> list[str]:
    """Return the list of problems. Empty means the upload is accepted."""
    problems = []
    if claims["repository"] != repository:
        problems.append(f"token is for {claims['repository']}, not {repository}")
    if not claims["ref"].startswith("refs/heads/"):
        problems.append(f"not a branch build: {claims['ref']}")
    if claims["event_name"] != "push":
        problems.append(f"not started by a push: {claims['event_name']}")
    if problems:
        return problems

    # The files of the commit the token names, not of the job's checkout.
    archive = subprocess.run(
        ["git", "-C", str(repo_dir), "archive", claims["sha"]],
        check=True,
        capture_output=True,
    ).stdout
    with tempfile.TemporaryDirectory() as tmp:
        tarfile.open(fileobj=io.BytesIO(archive)).extractall(tmp, filter="data")
        return verify(Path(tmp), repository.split("/")[1], min_version, public)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="owner/name")
    parser.add_argument("--repo-dir", type=Path, default=Path("."))
    parser.add_argument("--min-smithy-version", default="0")
    parser.add_argument("--key", type=Path, required=True)
    args = parser.parse_args()

    # GitHub's answer to the token request, on stdin. Never print the token.
    claims = verify_token(json.load(sys.stdin)["value"])
    print(f"token verified: {claims['repository']} {claims['ref']} {claims['sha']}")

    problems = check_upload(
        claims, args.repository, args.repo_dir, args.min_smithy_version, args.key
    )
    for problem in problems:
        print(problem)
    print("REFUSED" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
