-- Synthetic data only.
CREATE TABLE tickets_raw (id int PRIMARY KEY, tenant text NOT NULL, title text NOT NULL, secret_note text);
INSERT INTO tickets_raw VALUES (1,'ta','printer jam','internal-a'),(2,'ta','vpn down','internal-b'),(3,'tb','disk full','internal-c');
-- Approved view with field list (no secret_note).
CREATE VIEW tickets_v AS SELECT id, tenant, title FROM tickets_raw;
