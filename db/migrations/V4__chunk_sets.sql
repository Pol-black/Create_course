-- Набор фрагментов документа, полученный одним методом нарезки
CREATE TABLE chunk_set (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    method      TEXT   NOT NULL,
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

-- Источники версии раздела хранятся в content.source_chunk_ids.
UPDATE section_version sv
SET content = jsonb_set(
    sv.content,
    '{source_chunk_ids}',
    COALESCE(
        (
            SELECT jsonb_agg(l.chunk_id ORDER BY l.chunk_id)
            FROM section_version_chunk l
            WHERE l.section_version_id = sv.id
        ),
        '[]'::jsonb
    )
)
WHERE (
        jsonb_typeof(sv.content -> 'source_chunk_ids') IS DISTINCT FROM 'array'
        OR jsonb_array_length(
            CASE
                WHEN jsonb_typeof(sv.content -> 'source_chunk_ids') = 'array'
                THEN sv.content -> 'source_chunk_ids'
                ELSE '[]'::jsonb
            END
        ) = 0
    )
  AND EXISTS (
      SELECT 1
      FROM section_version_chunk l
      WHERE l.section_version_id = sv.id
  );

DROP TABLE section_version_chunk;
