-- Набор фрагментов документа, полученный одним методом нарезки
CREATE TABLE chunk_set (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    method      TEXT   NOT NULL CHECK (method IN ('baseline', 'document_based')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_chunk_set_document ON chunk_set(document_id);

-- Очищенные абзацы с уровнями заголовков и страницами
ALTER TABLE document
    ADD COLUMN paragraphs JSONB;

-- Фрагмент принадлежит набору
ALTER TABLE chunk
    ADD COLUMN chunk_set_id BIGINT REFERENCES chunk_set(id) ON DELETE CASCADE;

-- Курс помнит, какой набор фрагментов документа он использует
ALTER TABLE course_document
    ADD COLUMN chunk_set_id BIGINT REFERENCES chunk_set(id) ON DELETE SET NULL;

-- Для каждого документа с фрагментами создать набор baseline
INSERT INTO chunk_set (document_id, method)
SELECT DISTINCT document_id, 'baseline'
FROM chunk;

-- Старые фрагменты перенести в этот набор
UPDATE chunk c
SET chunk_set_id = s.id
FROM chunk_set s
WHERE s.document_id = c.document_id
  AND s.method = 'baseline';

-- Существующие курсы связать со старыми наборами их документов
UPDATE course_document cd
SET chunk_set_id = s.id
FROM chunk_set s
WHERE s.document_id = cd.document_id
  AND s.method = 'baseline';

-- Позиция уникальна внутри набора
ALTER TABLE chunk DROP CONSTRAINT uq_chunk_position;

ALTER TABLE chunk
    ADD CONSTRAINT uq_chunk_set_position UNIQUE (chunk_set_id, position);

CREATE INDEX idx_chunk_chunk_set ON chunk(chunk_set_id);
CREATE INDEX idx_course_document_chunk_set ON course_document(chunk_set_id);
