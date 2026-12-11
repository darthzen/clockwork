-- D29: per project, per ticket type, the AI reviewer and the grade at or
-- below which a run goes to a person; and an AI reviewer's hand-off.
ALTER TABLE projects ADD COLUMN ai_review jsonb NOT NULL DEFAULT '{}';
ALTER TABLE runs ADD COLUMN handoff_reason text,
                 ADD COLUMN handed_off_by text,
                 ADD COLUMN handed_off_at timestamptz;
ALTER TABLE ticket_events DROP CONSTRAINT ticket_events_kind_check;
ALTER TABLE ticket_events ADD CONSTRAINT ticket_events_kind_check CHECK (kind IN (
    'created','updated','commented','claimed','released','blocked','unblocked',
    'run_completed','run_failed','run_abandoned','check_recorded','verdict_recorded',
    'escalated','reopened','cancelled','cost_verified','handed_off'));
