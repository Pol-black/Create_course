CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE chunk
    ADD COLUMN embedding vector(384);

COMMENT ON COLUMN chunk.embedding IS 'Эмбеддинг текста фрагмента (модель EMBEDDING_MODEL, 384 dim)';
