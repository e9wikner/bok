-- A thread has no model of its own: the pass and every thread run on the one
-- model a human chooses in Inställningar -> Modell (migration 061,
-- services/llm_selection.py). Each run keeps the model it ran on in
-- `agent_runs.model`, so the column has nothing left to record.

ALTER TABLE threads DROP COLUMN model;
