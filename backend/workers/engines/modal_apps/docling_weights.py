"""
The Docling models baked into the ingestify-docling image (docling-remote, D3).

    python -m workers.engines.modal_apps.docling_weights bake      (image build, with network)
    verify(cache_dir)                                              (container start, offline)

The bake downloads each pinned repository at its commit into the Hugging Face cache
(MODEL_CACHE_DIR/hub), points the ref docling asks for (`main`, `v2.3.0`) at that
commit, checks the sha256 of every weight file against docling_protocol.MODELS,
checks RapidOCR's bundled ONNX models against RAPIDOCR_MODELS, and writes a manifest
(MANIFEST_PATH) of what is there. Any mismatch fails the image build.

At start the container runs verify(): each ref still names the pinned commit and
each weight file is the pinned blob (the cache names LFS blobs by their sha256, so
this costs no hashing). docling then loads them through its own lookup, with
HF_HUB_OFFLINE=1, exactly as the local worker does from its cache.

Standard library only at import (huggingface_hub is imported by bake()).
"""

import hashlib
import json
import os
import sys
from importlib import util as importlib_util
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from workers.engines.modal_apps import docling_protocol as protocol


class WeightsError(RuntimeError):
    """The baked models are not the pinned ones"""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def repo_dir(hub_dir: Path, repo: str) -> Path:
    return Path(hub_dir) / ("models--" + repo.replace("/", "--"))


def hub_dir_of(cache_dir: str = protocol.MODEL_CACHE_DIR) -> Path:
    return Path(cache_dir) / "hub"


def rapidocr_models_dir() -> Optional[Path]:
    """rapidocr/models of the installed wheel, without importing rapidocr"""
    spec = importlib_util.find_spec("rapidocr")
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(list(spec.submodule_search_locations)[0]) / "models"


def installed_versions() -> Dict[str, Optional[str]]:
    from importlib.metadata import PackageNotFoundError, version

    names = list(protocol.DOCLING_VERSIONS) + ["torch", "onnxruntime", "rapidocr"]
    found: Dict[str, Optional[str]] = {}
    for name in names:
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def _check_model(hub_dir: Path, model: Dict[str, Any], *, hash_files: bool) -> Dict[str, str]:
    root = repo_dir(hub_dir, model["repo"])
    ref = root / "refs" / model["ref"]
    if not ref.is_file() or ref.read_text().strip() != model["revision"]:
        raise WeightsError(f"{model['repo']}: refs/{model['ref']} does not name {model['revision']}")
    snapshot = root / "snapshots" / model["revision"]
    if not snapshot.is_dir():
        raise WeightsError(f"{model['repo']}: snapshot {model['revision']} is missing")
    seen = {}
    for name, expected in model["files"].items():
        path = snapshot / name
        if not path.exists():
            raise WeightsError(f"{model['repo']}: {name} is missing from {model['revision'][:12]}")
        # The cache names an LFS blob by its sha256; hash the content when asked (the bake)
        actual = sha256_of(path) if hash_files or not path.is_symlink() else Path(os.readlink(path)).name
        if actual != expected:
            raise WeightsError(f"{model['repo']}: {name} has sha256 {actual}, pinned {expected}")
        seen[name] = actual
    return seen


def _check_rapidocr(models_dir: Optional[Path]) -> Dict[str, str]:
    if models_dir is None or not models_dir.is_dir():
        raise WeightsError("rapidocr is not installed (its models ship in the wheel)")
    seen = {}
    for name, expected in protocol.RAPIDOCR_MODELS.items():
        path = models_dir / name
        if not path.is_file():
            raise WeightsError(f"rapidocr: {name} is missing")
        actual = sha256_of(path)
        if actual != expected:
            raise WeightsError(f"rapidocr: {name} has sha256 {actual}, pinned {expected}")
        seen[name] = actual
    return seen


def verify(cache_dir: str = protocol.MODEL_CACHE_DIR, *, hash_files: bool = False,
           rapidocr_dir: Optional[Path] = None, check_rapidocr: bool = True) -> Dict[str, Any]:
    """The pinned models as found in the cache; WeightsError when one differs"""
    hub = hub_dir_of(cache_dir)
    models = [{"repo": m["repo"], "ref": m["ref"], "revision": m["revision"],
               "files": _check_model(hub, m, hash_files=hash_files)} for m in protocol.MODELS]
    rapidocr = _check_rapidocr(rapidocr_dir or rapidocr_models_dir()) if check_rapidocr else {}
    return {"models": models, "rapidocr": rapidocr}


def bake(cache_dir: str = protocol.MODEL_CACHE_DIR, manifest_path: str = protocol.MANIFEST_PATH,
         download: Optional[Callable[..., str]] = None, versions: Optional[Callable[[], Dict]] = None,
         rapidocr_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Download the pinned snapshots, point docling's refs at them, verify, write the manifest"""
    if download is None:
        from huggingface_hub import snapshot_download as download
    hub = hub_dir_of(cache_dir)
    hub.mkdir(parents=True, exist_ok=True)
    for model in protocol.MODELS:
        path = Path(download(model["repo"], revision=model["revision"], cache_dir=str(hub)))
        if path.name != model["revision"]:
            raise WeightsError(f"{model['repo']}: downloaded {path.name}, pinned {model['revision']}")
        # docling asks for the ref (`main`, `v2.3.0`); offline, the cache resolves it here
        ref = repo_dir(hub, model["repo"]) / "refs" / model["ref"]
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(model["revision"])
    found = verify(cache_dir, hash_files=True, rapidocr_dir=rapidocr_dir)
    installed = (versions or installed_versions)()
    for name, pinned in protocol.DOCLING_VERSIONS.items():
        if installed.get(name) != pinned:
            raise WeightsError(f"{name} {installed.get(name)} is installed, pinned {pinned}")
    manifest = {**found, "versions": installed, "docling_version": installed.get("docling"),
                "protocol": protocol.PROTOCOL_VERSION}
    Path(manifest_path).parent.mkdir(parents=True, exist_ok=True)
    Path(manifest_path).write_text(json.dumps(manifest, sort_keys=True))
    return manifest


def read_manifest(manifest_path: str = protocol.MANIFEST_PATH) -> Dict[str, Any]:
    try:
        return json.loads(Path(manifest_path).read_text())
    except (OSError, ValueError):
        return {}


def main(argv: List[str]) -> int:
    if argv[1:] != ["bake"]:
        print("usage: python -m workers.engines.modal_apps.docling_weights bake")
        return 2
    manifest = bake()
    print(json.dumps(manifest, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
