import numpy as np

from autosnab.core.search import EMBEDDING_PATH, catalog, embedding_model


def main() -> None:
    offers = catalog()
    model = embedding_model(local_files_only=False)
    passages = [f"passage: {offer.search_name}" for offer in offers]
    matrix = np.asarray(list(model.embed(passages)), dtype=np.float32)
    if matrix.shape != (len(offers), model.embedding_size):
        raise ValueError(f"Unexpected catalog embedding shape: {matrix.shape}")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms == 0).any():
        raise ValueError("Catalog embeddings must be finite and nonzero")
    EMBEDDING_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.save(EMBEDDING_PATH, (matrix / norms).astype(np.float16), allow_pickle=False)
    print(f"Saved {matrix.shape[0]} embeddings to {EMBEDDING_PATH}")


if __name__ == "__main__":
    main()
