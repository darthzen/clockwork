-- D27: ticket types an agent may create without a verdict, per project.
-- Like chat (D25), an agent-created ticket of a listed type takes the
-- project's default_requires_verdict instead of being forced to true.
ALTER TABLE projects ADD COLUMN record_only_types jsonb NOT NULL DEFAULT '[]';
