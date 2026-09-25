-- Enable btree_gist extension required for PostgreSQL exclusion constraints (double booking guard)
CREATE EXTENSION IF NOT EXISTS btree_gist;
