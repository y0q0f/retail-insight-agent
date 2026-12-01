import fcntl
import hashlib
import json
import logging
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .documents import Document, load_documents

LOGGER = logging.getLogger(__name__)
COLLECTION_PREFIX = "retailinsight-"
INDEX_NAME = "documents.json"


class LocalEmbedder:
    """Load a pre-existing Sentence Transformers snapshot without network access."""

    def __init__(self, directory: Path):
        if not directory.is_dir():
            raise FileNotFoundError(f"Local embedding snapshot missing: {directory}")
        weights = sorted(directory.rglob("*.safetensors"))
        if not weights:
            raise ValueError(
                "Local embedding snapshot must contain safetensors weights"
            )

        from sentence_transformers import SentenceTransformer

        snapshot = hashlib.sha256()
        files = {*weights, *directory.rglob("*.json"), *directory.glob("*.model")}
        for path in sorted(files):
            snapshot.update(path.relative_to(directory).as_posix().encode())
            with path.open("rb") as stream:
                snapshot.update(hashlib.file_digest(stream, "sha256").digest())
        self.model_id = snapshot.hexdigest()
        self.model = SentenceTransformer(
            directory,
            device="cpu",
            local_files_only=True,
            trust_remote_code=False,
            token=False,
            model_kwargs={"use_safetensors": True},
        )

    def encode(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(
            texts, normalize_embeddings=True, batch_size=16, show_progress_bar=False
        ).tolist()


def load_embedder(directory: Path | None) -> LocalEmbedder | None:
    if directory is None:
        return None
    try:
        return LocalEmbedder(directory)
    except Exception as error:  # noqa: BLE001 - optional local backend boundary
        LOGGER.warning("Local embedding unavailable; using BM25 (%s)", error)
        return None


def open_chroma(index_dir: Path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(
        path=str(index_dir / "chroma"),
        settings=Settings(
            anonymized_telemetry=False, chroma_otel_collection_endpoint=""
        ),
    )


def _write_manifest(index_dir: Path, manifest: dict) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=index_dir, delete=False
    ) as stream:
        temp = Path(stream.name)
        try:
            json.dump(manifest, stream, ensure_ascii=False, indent=2)
            stream.close()
            os.replace(temp, index_dir / INDEX_NAME)
        finally:
            temp.unlink(missing_ok=True)


def rebuild_index(database: Path, root: Path, index_dir: Path, embedder=None) -> dict:
    index_dir.mkdir(parents=True, exist_ok=True)
    with (index_dir / ".build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        documents = load_documents(database, root)
        entries = [asdict(document) for document in documents]
        fingerprint = hashlib.sha256(
            json.dumps(entries, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        manifest = {"documents": entries, "vector": None}
        if embedder is not None:
            try:
                client = open_chroma(index_dir)
                name = (
                    COLLECTION_PREFIX
                    + hashlib.sha256(
                        f"{fingerprint}:{embedder.model_id}".encode()
                    ).hexdigest()[:40]
                )
                collection = client.get_or_create_collection(
                    name=name,
                    embedding_function=None,
                    configuration={"hnsw": {"space": "cosine"}},
                )
                if collection.count() != len(documents):
                    collection.upsert(
                        ids=[document.doc_id for document in documents],
                        embeddings=embedder.encode(
                            [document.searchable_text for document in documents]
                        ),
                    )
                    if collection.count() != len(documents):
                        raise RuntimeError("Incomplete Chroma index")
                manifest["vector"] = {"collection": name, "model_id": embedder.model_id}
            except Exception as error:  # noqa: BLE001 - optional local backend boundary
                LOGGER.warning(
                    "Chroma build unavailable; publishing BM25 index (%s)", error
                )

        _write_manifest(index_dir, manifest)
        if manifest["vector"] is not None:
            try:
                for old in client.list_collections():
                    if old.name.startswith(COLLECTION_PREFIX) and old.name != name:
                        client.delete_collection(old.name)
            except Exception as error:  # noqa: BLE001 - optional local backend boundary
                LOGGER.warning(
                    "Could not remove an obsolete Chroma collection (%s)", error
                )
        return manifest


def load_index(index_dir: Path) -> tuple[list[Document], dict | None]:
    manifest = json.loads((index_dir / INDEX_NAME).read_text(encoding="utf-8"))
    return [Document(**entry) for entry in manifest["documents"]], manifest["vector"]
