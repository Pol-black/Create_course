-- Курс строиться из нескольких документов
CREATE TABLE course_document (
    course_id   BIGINT NOT NULL REFERENCES course(id)   ON DELETE CASCADE,
    document_id BIGINT NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    position    INT    NOT NULL CHECK (position >= 0),   -- порядок документов в курсе
    PRIMARY KEY (course_id, document_id)
);

CREATE INDEX idx_course_document_document ON course_document(document_id);

-- Существующие курсы: один документ на курс
INSERT INTO course_document (course_id, document_id, position)
SELECT id, document_id, 0 FROM course;

ALTER TABLE course DROP COLUMN document_id;
