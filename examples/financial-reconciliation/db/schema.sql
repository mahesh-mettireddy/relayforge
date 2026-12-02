-- Synthetic example enterprise database (PRD section 7). Separate from the RelayForge application database.
-- Never part of a production image or a production Compose file (INV-20).
CREATE TABLE ledger_entries (
    entry_id      serial PRIMARY KEY,
    trade_ref     text          NOT NULL,
    account_id    text          NOT NULL,
    business_date date          NOT NULL,
    amount        numeric(18,2) NOT NULL,
    currency      char(3)       NOT NULL,
    revision      integer       NOT NULL DEFAULT 1 CHECK (revision >= 1),
    -- Not exposed through the approved view. It exists so least privilege is observable.
    internal_note text          NOT NULL DEFAULT 'synthetic internal note'
);
CREATE INDEX ledger_entries_date_ref_idx ON ledger_entries (business_date, trade_ref);

-- Approved read surface. RelayForge reads through named queries on this view only.
-- trade_ref is not unique: duplicate deliveries are visible so they can be counted.
CREATE VIEW settlement_ledger_v AS
    SELECT trade_ref, account_id, business_date, amount, currency, revision
    FROM ledger_entries;
