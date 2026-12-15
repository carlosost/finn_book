"""Download axe-core for the accessibility test, verified against a pinned hash."""

import base64
import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

URL = "https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz"
SHA512 = "FHfa+lmNjQZfJz1q8wKqIDwC6DExcHt/pkjNQb09a3NPjCKg2rhu5qb2S4r76ASyFNNtuFooJpZe37OgudVGtQ=="
TARGET = Path(__file__).resolve().parents[1] / ".cache/axe.min.js"


def main() -> None:
    if TARGET.is_file():
        return
    with urllib.request.urlopen(URL, timeout=60) as response:
        package = response.read()
    if base64.b64encode(hashlib.sha512(package).digest()).decode() != SHA512:
        raise SystemExit("axe-core does not match the pinned hash")
    with tarfile.open(fileobj=io.BytesIO(package)) as archive:
        script = archive.extractfile("package/axe.min.js")
        if script is None:
            raise SystemExit("axe.min.js is missing from the package")
        TARGET.parent.mkdir(exist_ok=True)
        TARGET.write_bytes(script.read())


if __name__ == "__main__":
    main()
