"""Import the same pinned GGUF shards as the local llama.cpp engine."""

import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request

from . import engine_assets as assets, engine_http


KEY = "qwen4-35b-a3b-ollama"
TAG = "sonjari-qwen4:35b-a3b-iq3xxs"
SHARDS = tuple(asset for asset in assets.DEFAULT_MODEL.assets if asset.name in {assets.MODEL_NAME, assets.SECOND_SHARD})


@contextmanager
def _source(data_dir, shard):
    stop = threading.Event()
    for variant in assets.DISTRIBUTIONS:
        cached = assets.asset_root(data_dir, variant) / shard.name
        if cached.is_file() and assets._matches(cached, shard, stop):
            with cached.open("rb") as source:
                yield source
            return
    # Use the engine's HTTPS origin and redirect policy. The blob API checks the pinned SHA-256 too.
    with assets._open(Request(shard.url, headers={"Accept-Encoding": "identity"})) as source:
        yield source


def _blocks(source, shard, advance):
    digest = hashlib.sha256()
    sent = 0
    while block := source.read(4 * assets.CHUNK):
        sent += len(block)
        if sent > shard.size:
            raise assets.AssetError("asset_size_mismatch")
        digest.update(block)
        if sent == shard.size and digest.hexdigest() != shard.sha256:
            raise assets.AssetError("asset_hash_mismatch")
        yield block
        if sent == shard.size or sent % (64 * assets.CHUNK) == 0:
            advance(sent)
    if sent != shard.size:
        raise assets.AssetError("asset_size_mismatch")


def import_shards(base_url: str, data_dir: Path, stream, progress) -> None:
    """Stream to Ollama's content store without a second scratch copy or a merged GGUF."""
    if not engine_http.is_loopback(base_url):
        raise assets.AssetError("local_ollama_required")
    completed = 0
    total = sum(shard.size for shard in SHARDS)
    files = {}
    with engine_http.client(base_url, timeout=120.0) as client:
        for shard in SHARDS:
            digest = "sha256:" + shard.sha256
            url = f"{base_url}/api/blobs/{digest}"
            response = client.head(url)
            if response.status_code == 404:
                with _source(data_dir, shard) as source:
                    uploaded = client.post(url, headers={"Content-Length": str(shard.size)},
                                           content=_blocks(source, shard, lambda n: progress(completed + n, total)))
                uploaded.raise_for_status()
            else:
                response.raise_for_status()
            completed += shard.size
            files[shard.name] = digest
            progress(completed, total)
    # Equivalent to FROM ./UD-IQ3_XXS in a Modelfile when that directory contains only these two shards.
    # Keep the GGUF chat template and leave num_ctx to the user's model selection.
    for event in stream(f"{base_url}/api/create", {"model": TAG, "files": files, "stream": True}):
        if event.get("error"):
            raise assets.AssetError(str(event["error"]))
        if event.get("status") == "success":
            return
    raise assets.AssetError("ollama_create_did_not_finish")
