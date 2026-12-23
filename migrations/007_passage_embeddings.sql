-- Embedding metadata. The column stays untyped `vector`, so several models can coexist;
-- each model gets a partial expression index at its fixed dimension.
ALTER TABLE passage_embedding ADD COLUMN IF NOT EXISTS dimensions integer;
ALTER TABLE passage_embedding ADD COLUMN IF NOT EXISTS input_sha256 text;
ALTER TABLE passage_embedding
    ADD COLUMN IF NOT EXISTS embedded_at timestamptz NOT NULL DEFAULT now();

-- google/gemini-embedding-001 at 1536 dimensions (llm.EMBEDDING_DIMENSIONS), cosine distance.
-- Queries must use the same expression and model filter to use it (see kb.py).
CREATE INDEX IF NOT EXISTS passage_embedding_gemini_001_1536
    ON passage_embedding USING hnsw ((embedding::vector(1536)) vector_cosine_ops)
    WHERE model = 'google/gemini-embedding-001';
