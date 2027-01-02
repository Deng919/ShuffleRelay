"""Create the signed update.json for a built ShuffleRelay.exe."""

from argparse import ArgumentParser
import base64
from dataclasses import asdict
import json
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key

from updater import PUBLIC_KEY, VERSION, Release, digest_file


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("key", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    key = load_pem_private_key(args.key.read_bytes(), password=None)
    if key.public_key().public_bytes_raw() != PUBLIC_KEY:
        parser.error("Signing key does not match ShuffleRelay's public key.")
    release = Release(VERSION, args.exe.stat().st_size, digest_file(args.exe))
    signature = base64.b64encode(key.sign(release.signed_bytes())).decode("ascii")
    manifest = {**asdict(release), "signature": signature}
    Release.verify(manifest)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
