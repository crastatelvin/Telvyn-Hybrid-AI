-- Extensions used by the Telvyn platform.
-- The pgvector image ships these extensions; creating them here keeps a fresh
-- volume ready for RAG migrations without a manual step.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
