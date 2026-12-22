"""Sign and verify a list of checksums of a feedstock's CI files.

sign:   what the trusted re-render service would do after a re-render.
verify: what the upload server would do before publishing a package.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from packaging.version import Version

# Everything conda-smithy generates that decides what CI runs.
CI_PATHS = [
    ".github/workflows",
    ".azure-pipelines",
    ".scripts",
    ".ci_support",
    "azure-pipelines.yml",
]
MANIFEST = ".ci-fingerprint.json"
SIGNATURE = ".ci-fingerprint.sig"


def ci_files(feedstock: Path) -> dict[str, str]:
    """Path -> sha256 of every CI file in the feedstock."""
    files = {}
    for entry in CI_PATHS:
        path = feedstock / entry
        found = [path] if path.is_file() else sorted(path.rglob("*"))
        for f in found:
            if f.is_file():
                name = f.relative_to(feedstock).as_posix()
                files[name] = hashlib.sha256(f.read_bytes()).hexdigest()
    return files


def keygen(private: Path, public: Path) -> None:
    key = Ed25519PrivateKey.generate()
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )


def sign(feedstock: Path, name: str, smithy_version: str, private: Path) -> None:
    key = serialization.load_pem_private_key(private.read_bytes(), password=None)
    manifest = json.dumps(
        {
            "feedstock": name,
            "smithy_version": smithy_version,
            "files": ci_files(feedstock),
        },
        indent=2,
        sort_keys=True,
    ).encode()
    (feedstock / MANIFEST).write_bytes(manifest)
    (feedstock / SIGNATURE).write_text(key.sign(manifest).hex() + "\n")


def verify(feedstock: Path, name: str, min_version: str, public: Path) -> list[str]:
    """Return the list of problems. Empty means the CI files are accepted."""
    try:
        manifest = (feedstock / MANIFEST).read_bytes()
        signature = bytes.fromhex((feedstock / SIGNATURE).read_text().strip())
    except (OSError, ValueError):
        return ["no readable fingerprint"]

    key = serialization.load_pem_public_key(public.read_bytes())
    try:
        key.verify(signature, manifest)
    except InvalidSignature:
        return ["signature is not valid"]

    # Only now is the content of the manifest trusted.
    data = json.loads(manifest)
    problems = []
    if data["feedstock"] != name:
        problems.append(f"fingerprint is for {data['feedstock']}, not {name}")
    if Version(data["smithy_version"]) < Version(min_version):
        problems.append(
            f"conda-smithy {data['smithy_version']} is older than {min_version}"
        )
    signed, actual = data["files"], ci_files(feedstock)
    for path in sorted(signed.keys() | actual.keys()):
        if path not in actual:
            problems.append(f"missing: {path}")
        elif path not in signed:
            problems.append(f"not in fingerprint: {path}")
        elif signed[path] != actual[path]:
            problems.append(f"changed: {path}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("keygen", help="create a test key pair")
    p.add_argument("private", type=Path)
    p.add_argument("public", type=Path)

    p = sub.add_parser("sign", help="write the signed fingerprint")
    p.add_argument("feedstock", type=Path)
    p.add_argument("--name", help="default: the folder name")
    p.add_argument("--smithy-version", required=True)
    p.add_argument("--key", type=Path, required=True)

    p = sub.add_parser("verify", help="check the CI files against the fingerprint")
    p.add_argument("feedstock", type=Path)
    p.add_argument("--name", help="default: the folder name")
    p.add_argument("--min-smithy-version", default="0")
    p.add_argument("--key", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "keygen":
        keygen(args.private, args.public)
        return 0

    feedstock = args.feedstock.resolve()
    name = args.name or feedstock.name
    if args.command == "sign":
        sign(feedstock, name, args.smithy_version, args.key)
        return 0

    problems = verify(feedstock, name, args.min_smithy_version, args.key)
    for problem in problems:
        print(problem)
    print("REFUSED" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
