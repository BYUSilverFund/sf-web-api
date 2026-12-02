-- Explicit migration only. Never run automatically at API/publisher startup.
-- Add metadata without rewriting existing Quant/PDF values.
ALTER TABLE chatbot.ingestion_state ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE chatbot.embeddings ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
-- Physical PDF pages are inapplicable to native Office evidence.
ALTER TABLE chatbot.embeddings ALTER COLUMN page DROP NOT NULL;
