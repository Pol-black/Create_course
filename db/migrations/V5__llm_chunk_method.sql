-- Разрешить метод деления на фрагменты с помощью LLM
ALTER TABLE chunk_set DROP CONSTRAINT IF EXISTS chunk_set_method_check;

ALTER TABLE chunk_set
    ADD CONSTRAINT chunk_set_method_check
    CHECK (method IN ('baseline', 'document_based', 'llm_based'));
